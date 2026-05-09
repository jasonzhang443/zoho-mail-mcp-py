#!/usr/bin/env python3
"""
MCP Server for Zoho Mail.

Provides tools to interact with Zoho Mail API: reading, searching, sending
emails, managing folders, and handling attachments. Uses OAuth 2.0 with
automatic access token refresh.

Environment Variables Required:
    ZOHO_CLIENT_ID      - OAuth 2.0 client ID from Zoho API Console
    ZOHO_CLIENT_SECRET  - OAuth 2.0 client secret from Zoho API Console
    ZOHO_REFRESH_TOKEN  - OAuth 2.0 refresh token (see README for setup)
    ZOHO_REGION         - Data center: 'us' (default), 'eu', 'in', 'au', 'jp', 'ca'

Available Tools:
    zohomail_list_accounts      - List all Zoho Mail accounts
    zohomail_list_folders       - List folders for an account
    zohomail_list_messages      - List messages in a folder (paginated)
    zohomail_list_sent_messages - List sent messages (uses in:sent search)
    zohomail_search_messages    - Search messages by query (field-prefix operators required)
    zohomail_get_message        - Get full message content
    zohomail_send_email         - Send a new email
    zohomail_reply_email        - Reply (or reply-all) to a message
    zohomail_forward_email      - Forward a message
    zohomail_move_message       - Move messages to a different folder
    zohomail_delete_message     - Delete or trash a message
    zohomail_list_attachments   - List attachments for a message
    zohomail_download_attachment - Download an attachment to disk
    zohomail_upload_attachment  - Upload a local file as an attachment
"""

import datetime
import json
import os
import time
from enum import Enum
from typing import Any, List, Optional

import httpx
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field, field_validator

# ==============================================================================
# Server Initialization
# ==============================================================================

mcp = FastMCP("zohomail_mcp")

# ==============================================================================
# Constants
# ==============================================================================

_REGION_API_DOMAINS: dict[str, str] = {
    "us": "https://mail.zoho.com",
    "eu": "https://mail.zoho.eu",
    "in": "https://mail.zoho.in",
    "au": "https://mail.zoho.com.au",
    "jp": "https://mail.zoho.jp",
    "ca": "https://mail.zohocloud.ca",
}

_REGION_ACCOUNTS_DOMAINS: dict[str, str] = {
    "us": "https://accounts.zoho.com",
    "eu": "https://accounts.zoho.eu",
    "in": "https://accounts.zoho.in",
    "au": "https://accounts.zoho.com.au",
    "jp": "https://accounts.zoho.jp",
    "ca": "https://accounts.zohocloud.ca",
}

# ==============================================================================
# OAuth Token Manager
# ==============================================================================


class _TokenManager:
    """Manages Zoho OAuth 2.0 access tokens with automatic refresh."""

    def __init__(self) -> None:
        self._access_token: Optional[str] = None
        self._token_expires_at: float = 0.0
        self.client_id: str = os.environ.get("ZOHO_CLIENT_ID", "")
        self.client_secret: str = os.environ.get("ZOHO_CLIENT_SECRET", "")
        self.refresh_token: str = os.environ.get("ZOHO_REFRESH_TOKEN", "")
        self.region: str = os.environ.get("ZOHO_REGION", "us").lower()

    @property
    def api_base(self) -> str:
        return _REGION_API_DOMAINS.get(self.region, _REGION_API_DOMAINS["us"]) + "/api"

    @property
    def accounts_base(self) -> str:
        return _REGION_ACCOUNTS_DOMAINS.get(self.region, _REGION_ACCOUNTS_DOMAINS["us"])

    def _validate_config(self) -> Optional[str]:
        missing = []
        if not self.client_id:
            missing.append("ZOHO_CLIENT_ID")
        if not self.client_secret:
            missing.append("ZOHO_CLIENT_SECRET")
        if not self.refresh_token:
            missing.append("ZOHO_REFRESH_TOKEN")
        if missing:
            return (
                f"Error: Missing required environment variable(s): {', '.join(missing)}. "
                "See the README for setup instructions."
            )
        return None

    async def get_access_token(self) -> str:
        """Return a valid access token, refreshing automatically if expired."""
        config_error = self._validate_config()
        if config_error:
            raise ValueError(config_error)
        # Refresh 60 seconds before expiry to avoid edge cases
        if not self._access_token or time.time() >= self._token_expires_at - 60:
            await self._refresh_access_token()
        assert self._access_token is not None
        return self._access_token

    async def _refresh_access_token(self) -> None:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.accounts_base}/oauth/v2/token",
                params={
                    "grant_type": "refresh_token",
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "refresh_token": self.refresh_token,
                },
                timeout=30.0,
            )
            response.raise_for_status()
            data = response.json()
            if "error" in data:
                raise ValueError(
                    f"Token refresh failed: {data['error']}. "
                    "Ensure ZOHO_REFRESH_TOKEN is valid and has not expired."
                )
            self._access_token = data["access_token"]
            self._token_expires_at = time.time() + int(data.get("expires_in", 3600))


_token_manager = _TokenManager()

# ==============================================================================
# Shared API Client
# ==============================================================================


async def _api_request(
    method: str,
    path: str,
    params: Optional[dict] = None,
    json_data: Optional[dict] = None,
    files: Optional[dict] = None,
    raw_response: bool = False,
) -> Any:
    """Make an authenticated request to the Zoho Mail API."""
    token = await _token_manager.get_access_token()
    headers: dict[str, str] = {"Authorization": f"Zoho-oauthtoken {token}"}
    if json_data is not None and files is None:
        headers["Content-Type"] = "application/json"

    url = f"{_token_manager.api_base}{path}"

    async with httpx.AsyncClient() as client:
        response = await client.request(
            method=method.upper(),
            url=url,
            headers=headers,
            params=params,
            json=json_data if files is None else None,
            files=files,
            timeout=60.0,
        )
        response.raise_for_status()
        if raw_response:
            return response.content
        return response.json()


def _handle_error(e: Exception) -> str:
    """Format exceptions into clear, actionable error messages."""
    if isinstance(e, ValueError):
        return str(e)
    if isinstance(e, httpx.HTTPStatusError):
        status = e.response.status_code
        try:
            body = e.response.json()
            detail = (
                body.get("data", {}).get("moreDetails", "")
                or body.get("message", "")
                or ""
            )
        except Exception:
            detail = e.response.text[:300]
        if status == 401:
            return (
                f"Error: Authentication failed. Verify ZOHO_CLIENT_ID, "
                f"ZOHO_CLIENT_SECRET, and ZOHO_REFRESH_TOKEN. {detail}"
            )
        if status == 403:
            return (
                "Error: Permission denied. Ensure the OAuth token includes the required "
                "ZohoMail scopes (messages, folders, accounts). "
                f"{detail}"
            )
        if status == 404:
            return (
                "Error: Resource not found. Double-check account_id, folder_id, "
                f"or message_id. {detail}"
            )
        if status == 429:
            return (
                "Error: Rate limit exceeded (30 requests/minute). "
                "Wait a moment before retrying."
            )
        return f"Error: API request failed (HTTP {status}). {detail}"
    if isinstance(e, httpx.TimeoutException):
        return "Error: Request timed out. Please try again."
    return f"Error: {type(e).__name__}: {str(e)}"


def _fmt_ts(ts_ms: Any) -> str:
    """Convert a Unix timestamp in milliseconds to a readable UTC string."""
    try:
        ts = int(str(ts_ms)) / 1000
        return datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d %H:%M UTC")
    except Exception:
        return str(ts_ms)


# ==============================================================================
# Shared Enums
# ==============================================================================


class ResponseFormat(str, Enum):
    """Output format for tool responses."""
    MARKDOWN = "markdown"
    JSON = "json"


# ==============================================================================
# Input Models
# ==============================================================================


class ListAccountsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    response_format: ResponseFormat = Field(
        default=ResponseFormat.MARKDOWN,
        description="Output format: 'markdown' (human-readable) or 'json' (machine-readable).",
    )


class ListFoldersInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(
        ...,
        description="Zoho Mail account ID (numeric string). Use zohomail_list_accounts to retrieve this.",
        min_length=1,
    )
    response_format: ResponseFormat = Field(
        default=ResponseFormat.MARKDOWN,
        description="Output format: 'markdown' or 'json'.",
    )


class ListMessagesInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    folder_id: str = Field(
        ...,
        description="Folder ID to list messages from. Use zohomail_list_folders to find this.",
        min_length=1,
    )
    limit: Optional[int] = Field(
        default=20,
        description="Number of messages to return (1-200). Default 20.",
        ge=1,
        le=200,
    )
    start: Optional[int] = Field(
        default=1,
        description="1-based pagination offset. Default 1 (first page).",
        ge=1,
    )
    response_format: ResponseFormat = Field(
        default=ResponseFormat.MARKDOWN,
        description="Output format: 'markdown' or 'json'.",
    )


class ListSentMessagesInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    limit: Optional[int] = Field(
        default=20,
        description="Number of messages to return (1-200). Default 20.",
        ge=1,
        le=200,
    )
    start: Optional[int] = Field(
        default=1,
        description="1-based pagination offset. Default 1 (first page).",
        ge=1,
    )
    response_format: ResponseFormat = Field(
        default=ResponseFormat.MARKDOWN,
        description="Output format: 'markdown' or 'json'.",
    )


class SearchMessagesInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    search_key: str = Field(
        ...,
        description=(
            "Search query string. Must use Zoho field-prefix operators: "
            "'from:email@example.com', 'to:email@example.com', 'subject:text', "
            "'in:sent', 'in:inbox', or combine with '::' (e.g., 'from:boss@co.com::subject:report'). "
            "Bare keyword searches (e.g. 'budget') are not supported and will cause API errors."
        ),
        min_length=1,
        max_length=500,
    )

    @field_validator("search_key")
    @classmethod
    def validate_search_key(cls, v: str) -> str:
        """Reject bare keyword searches that reliably crash the Zoho search API."""
        # A valid query must contain at least one field operator (word followed by colon)
        segments = [s.strip() for s in v.split("::")]
        for segment in segments:
            if ":" not in segment:
                raise ValueError(
                    f"Invalid search_key: '{segment}' is a bare keyword. "
                    "Zoho Mail requires field-prefix operators such as "
                    "'from:addr', 'to:addr', 'subject:text', 'in:sent', or 'in:inbox'. "
                    "Use 'subject:keyword' to search by keyword."
                )
        return v
    folder_id: Optional[str] = Field(
        default=None,
        description="Restrict search to a specific folder ID. Omit to search all folders.",
    )
    limit: Optional[int] = Field(default=20, description="Max results to return (1-200).", ge=1, le=200)
    start: Optional[int] = Field(default=1, description="1-based pagination offset.", ge=1)
    response_format: ResponseFormat = Field(
        default=ResponseFormat.MARKDOWN,
        description="Output format: 'markdown' or 'json'.",
    )


class GetMessageInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    folder_id: str = Field(..., description="Folder ID containing the message.", min_length=1)
    message_id: str = Field(..., description="Message ID to retrieve.", min_length=1)
    include_headers: bool = Field(
        default=False,
        description="If True, also fetches and includes raw RFC email headers.",
    )
    response_format: ResponseFormat = Field(
        default=ResponseFormat.MARKDOWN,
        description="Output format: 'markdown' or 'json'.",
    )


class SendEmailInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID to send from.", min_length=1)
    from_address: str = Field(
        ...,
        description="Sender email address (must belong to the Zoho account).",
        min_length=3,
    )
    to_address: str = Field(
        ...,
        description="Recipient email address(es). Separate multiple with commas.",
        min_length=3,
    )
    subject: str = Field(..., description="Email subject line.", min_length=1, max_length=500)
    content: str = Field(..., description="Email body (HTML or plain text).", min_length=1)
    cc_address: Optional[str] = Field(default=None, description="CC recipient(s), comma-separated.")
    bcc_address: Optional[str] = Field(default=None, description="BCC recipient(s), comma-separated.")
    mail_format: Optional[str] = Field(
        default="html",
        description="Body format: 'html' (default) or 'plaintext'.",
    )
    attachment_store_names: Optional[List[str]] = Field(
        default=None,
        description="storeName value(s) from zohomail_upload_attachment calls.",
    )
    attachment_paths: Optional[List[str]] = Field(
        default=None,
        description="attachmentPath value(s) from zohomail_upload_attachment (same order as store names).",
    )
    attachment_names: Optional[List[str]] = Field(
        default=None,
        description="Friendly file names for attachments (same order as store names).",
    )


class ReplyEmailInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    message_id: str = Field(..., description="ID of the message to reply to.", min_length=1)
    from_address: str = Field(..., description="Sender email address.", min_length=3)
    content: str = Field(..., description="Reply body content.", min_length=1)
    reply_all: bool = Field(
        default=False,
        description="If True, replies to all original recipients. If False, replies only to the sender.",
    )
    subject: Optional[str] = Field(
        default=None,
        description="Custom reply subject. Defaults to 'Re: <original subject>' if omitted.",
    )
    cc_address: Optional[str] = Field(
        default=None, description="Additional CC recipients, comma-separated."
    )


class ForwardEmailInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    message_id: str = Field(..., description="ID of the message to forward.", min_length=1)
    from_address: str = Field(..., description="Sender email address.", min_length=3)
    to_address: str = Field(
        ...,
        description="Forward-to recipient email address(es), comma-separated.",
        min_length=3,
    )
    content: Optional[str] = Field(
        default=None,
        description="Optional text to prepend before the forwarded message body.",
    )
    subject: Optional[str] = Field(
        default=None,
        description="Custom forward subject. Defaults to 'Fwd: <original subject>' if omitted.",
    )
    cc_address: Optional[str] = Field(default=None, description="CC recipients, comma-separated.")


class MoveMessageInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    message_ids: List[str] = Field(
        ...,
        description="One or more message IDs to move. Pass as a list even for a single message.",
        min_length=1,
    )
    dest_folder_id: str = Field(
        ...,
        description="Destination folder ID. Use zohomail_list_folders to find folder IDs.",
        min_length=1,
    )


class DeleteMessageInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    folder_id: str = Field(..., description="Folder ID currently containing the message.", min_length=1)
    message_id: str = Field(..., description="Message ID to delete.", min_length=1)
    hard_delete: bool = Field(
        default=False,
        description=(
            "If False (default), message is moved to Trash (recoverable). "
            "If True, message is permanently and irreversibly deleted."
        ),
    )


class ListAttachmentsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    folder_id: str = Field(..., description="Folder ID containing the message.", min_length=1)
    message_id: str = Field(..., description="Message ID to list attachments for.", min_length=1)
    response_format: ResponseFormat = Field(
        default=ResponseFormat.MARKDOWN,
        description="Output format: 'markdown' or 'json'.",
    )


class DownloadAttachmentInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    folder_id: str = Field(..., description="Folder ID containing the message.", min_length=1)
    message_id: str = Field(..., description="Message ID.", min_length=1)
    attachment_id: str = Field(
        ...,
        description="Attachment ID to download. Use zohomail_list_attachments to find this.",
        min_length=1,
    )
    save_path: str = Field(
        ...,
        description="Absolute local file path where the attachment will be saved (e.g., '/tmp/report.pdf').",
        min_length=1,
    )


class UploadAttachmentInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    account_id: str = Field(..., description="Zoho Mail account ID.", min_length=1)
    file_path: str = Field(
        ...,
        description="Absolute local path of the file to upload (e.g., '/tmp/invoice.pdf').",
        min_length=1,
    )
    file_name: Optional[str] = Field(
        default=None,
        description="Override the file name shown in the email. Defaults to the file's base name.",
    )


# ==============================================================================
# Tools
# ==============================================================================


@mcp.tool(
    name="zohomail_list_accounts",
    annotations={
        "title": "List Zoho Mail Accounts",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def zohomail_list_accounts(params: ListAccountsInput) -> str:
    """List all Zoho Mail accounts for the authenticated user.

    This is typically the first tool to call in any workflow. The account_id
    returned here is required by every other Zoho Mail tool.

    Args:
        params (ListAccountsInput): Input with response_format preference.

    Returns:
        str: List of email accounts including IDs, display names, and email
             addresses. Format depends on response_format parameter.

        Markdown success example:
            # Zoho Mail Accounts
            ## Jason Zhang (123456789)
            - Email: jason@example.com
            - Account ID: `123456789`

        JSON success example:
            {"accounts": [{"accountId": "123456789", "emailAddress": "..."}]}

        Error example:
            "Error: Missing required environment variable(s): ZOHO_CLIENT_ID"

    Examples:
        - Use when: Starting any Zoho Mail workflow to find the account_id
        - Use when: "What email accounts do I have on Zoho?"
        - Don't use when: You already know the account_id
    """
    try:
        data = await _api_request("GET", "/accounts")
        accounts = data.get("data", [])
        if not accounts:
            return "No Zoho Mail accounts found for this user."

        if params.response_format == ResponseFormat.JSON:
            return json.dumps({"accounts": accounts}, indent=2)

        lines = ["# Zoho Mail Accounts", ""]
        for acc in accounts:
            name = acc.get("displayName", "Unknown")
            aid = acc.get("accountId", "")
            email = acc.get("emailAddress", "")
            atype = acc.get("accountType", "")
            lines.append(f"## {name} ({aid})")
            lines.append(f"- **Email:** {email}")
            lines.append(f"- **Account ID:** `{aid}`")
            if atype:
                lines.append(f"- **Type:** {atype}")
            lines.append("")
        return "\n".join(lines)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_list_folders",
    annotations={
        "title": "List Zoho Mail Folders",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def zohomail_list_folders(params: ListFoldersInput) -> str:
    """List all folders (Inbox, Sent, Drafts, custom folders, etc.) for a Zoho Mail account.

    Returns folder names, IDs, and message counts. Folder IDs are needed for
    zohomail_list_messages, zohomail_get_message, and zohomail_move_message.

    Args:
        params (ListFoldersInput): Contains account_id and response_format.

    Returns:
        str: List of folders with IDs, names, and unread/total counts.

        Markdown example:
            # Zoho Mail Folders
            - **Inbox** (ID: `1234`) — 3 unread / 120 total
            - **Sent** (ID: `1235`) — 0 unread / 85 total

        JSON example:
            {"folders": [{"folderId": "1234", "folderName": "Inbox", ...}]}

        Error example:
            "Error: Resource not found. Double-check account_id."

    Examples:
        - Use when: Need a folder_id for listing or moving messages
        - Use when: "Show me all my email folders"
        - Don't use when: You already know the folder_id
    """
    try:
        data = await _api_request("GET", f"/accounts/{params.account_id}/folders")
        folders = data.get("data", [])
        if not folders:
            return "No folders found for this account."

        if params.response_format == ResponseFormat.JSON:
            return json.dumps({"folders": folders}, indent=2)

        lines = ["# Zoho Mail Folders", ""]
        for folder in folders:
            name = folder.get("folderName", "Unknown")
            fid = folder.get("folderId", "")
            unread = folder.get("unreadCount", 0)
            total = folder.get("totalCount", 0)
            lines.append(f"- **{name}** (ID: `{fid}`) — {unread} unread / {total} total")
        return "\n".join(lines)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_list_messages",
    annotations={
        "title": "List Messages in a Zoho Mail Folder",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def zohomail_list_messages(params: ListMessagesInput) -> str:
    """List email messages in a specific Zoho Mail folder with pagination.

    Returns message summaries (ID, subject, sender, date, read status).
    To read the full body of a message, use zohomail_get_message.

    Args:
        params (ListMessagesInput): Contains account_id, folder_id, limit (1-200),
            start (1-based offset), and response_format.

    Returns:
        str: Paginated list of message summaries with IDs, subjects, senders, timestamps.
             Includes pagination hint when more messages are available.

        Success schema (JSON):
        {
            "total": int,
            "count": int,
            "start": int,
            "has_more": bool,
            "next_start": int | null,
            "messages": [{"messageId": str, "subject": str, "fromAddress": str, ...}]
        }

        Error example:
            "Error: Resource not found. Double-check account_id or folder_id."

    Examples:
        - Use when: "Show me my last 20 emails"
        - Use when: Browsing a folder's messages
        - Don't use when: You need the full email body (use zohomail_get_message instead)
        - Don't use when: You want to search (use zohomail_search_messages instead)
    """
    try:
        data = await _api_request(
            "GET",
            f"/accounts/{params.account_id}/messages",
            params={
                "folderId": params.folder_id,
                "limit": params.limit,
                "start": params.start,
            },
        )
        messages = data.get("data", [])
        total = int(data.get("info", {}).get("totalCount", 0))

        if not messages:
            return "No messages found in this folder."

        has_more = (params.start - 1 + len(messages)) < total
        next_start = params.start + len(messages) if has_more else None

        if params.response_format == ResponseFormat.JSON:
            return json.dumps(
                {
                    "total": total,
                    "count": len(messages),
                    "start": params.start,
                    "has_more": has_more,
                    "next_start": next_start,
                    "messages": messages,
                },
                indent=2,
            )

        lines = [
            f"# Messages (start={params.start}, showing {len(messages)} of {total})",
            "",
        ]
        for msg in messages:
            subject = msg.get("subject", "(No Subject)")
            sender = msg.get("fromAddress", "Unknown")
            ts = _fmt_ts(msg.get("receivedTime", 0))
            mid = msg.get("messageId", "")
            unread_tag = " **[UNREAD]**" if not msg.get("isRead") else ""
            has_att = " 📎" if msg.get("hasAttachment") else ""
            lines.append(f"- **{subject}**{unread_tag}{has_att}")
            lines.append(f"  From: {sender} | Date: {ts} | ID: `{mid}`")
        if has_more:
            lines.append(f"\n_More messages available. Use start={next_start} to continue._")
        return "\n".join(lines)
    except Exception as e:
        if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 404:
            if params.response_format == ResponseFormat.JSON:
                return json.dumps(
                    {
                        "total": 0,
                        "count": 0,
                        "start": params.start,
                        "has_more": False,
                        "next_start": None,
                        "messages": [],
                    },
                    indent=2,
                )
            return "No messages found in this folder."
        return _handle_error(e)


@mcp.tool(
    name="zohomail_list_sent_messages",
    annotations={
        "title": "List Sent Messages in Zoho Mail",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def zohomail_list_sent_messages(params: ListSentMessagesInput) -> str:
    """List messages from the Sent folder of a Zoho Mail account.

    Uses Zoho's 'in:sent' search to reliably retrieve sent mail without
    requiring a folder ID. Prefer this over zohomail_list_messages when
    looking for emails you have sent.

    Args:
        params (ListSentMessagesInput): Contains account_id, limit (1-200),
            start (1-based offset), and response_format.

    Returns:
        str: Paginated list of sent message summaries with IDs, subjects,
             recipients, and timestamps.

    Examples:
        - Use when: "Show me my sent emails"
        - Use when: "What emails have I sent recently?"
        - Don't use when: You need the full email body (use zohomail_get_message)
    """
    try:
        data = await _api_request(
            "GET",
            f"/accounts/{params.account_id}/messages/search",
            params={
                "searchKey": "in:sent",
                "limit": params.limit,
                "start": params.start,
            },
        )
        messages = data.get("data", [])
        if not messages:
            if params.response_format == ResponseFormat.JSON:
                return json.dumps(
                    {
                        "total": 0,
                        "count": 0,
                        "start": params.start,
                        "has_more": False,
                        "next_start": None,
                        "messages": [],
                    },
                    indent=2,
                )
            return "No sent messages found."

        total = int(data.get("info", {}).get("searchResultCount", len(messages)))
        has_more = (params.start - 1 + len(messages)) < total
        next_start = params.start + len(messages) if has_more else None

        if params.response_format == ResponseFormat.JSON:
            return json.dumps(
                {
                    "total": total,
                    "count": len(messages),
                    "start": params.start,
                    "has_more": has_more,
                    "next_start": next_start,
                    "messages": messages,
                },
                indent=2,
            )

        lines = [
            f"# Sent Messages (start={params.start}, showing {len(messages)} of {total})",
            "",
        ]
        for msg in messages:
            subject = msg.get("subject", "(No Subject)")
            to_addr = msg.get("toAddress", "Unknown")
            ts = _fmt_ts(msg.get("sentDateInGMT", msg.get("receivedTime", 0)))
            mid = msg.get("messageId", "")
            has_att = " 📎" if msg.get("hasAttachment") else ""
            lines.append(f"- **{subject}**{has_att}")
            lines.append(f"  To: {to_addr} | Date: {ts} | ID: `{mid}`")
        if has_more:
            lines.append(f"\n_More messages available. Use start={next_start} to continue._")
        return "\n".join(lines)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_search_messages",
    annotations={
        "title": "Search Zoho Mail Messages",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def zohomail_search_messages(params: SearchMessagesInput) -> str:
    """Search email messages in a Zoho Mail account using Zoho search syntax.

    Supports field-specific operators:
      - 'from:user@example.com'   — filter by sender
      - 'to:user@example.com'     — filter by recipient
      - 'subject:budget report'   — filter by subject text
      - 'A::B'                    — AND two conditions together

    Example: 'from:boss@company.com::subject:Q4 report'

    Args:
        params (SearchMessagesInput): Contains account_id, search_key,
            optional folder_id, limit (1-200), start (1-based), and response_format.

    Returns:
        str: Matching messages with IDs, subjects, senders, folder IDs, and timestamps.

        Success schema (JSON):
        {
            "total": int,
            "count": int,
            "start": int,
            "has_more": bool,
            "next_start": int | null,
            "messages": [{"messageId": str, "subject": str, "folderId": str, ...}]
        }

        No results: "No messages found matching '<search_key>'."
        Error: "Error: <description>"

    Examples:
        - Use when: "Find emails from john about the project proposal"
        - Use when: "Search for unread emails with subject 'invoice'"
        - Don't use when: You want to list all messages in a folder (use zohomail_list_messages)
    """
    try:
        query_params: dict = {
            "searchKey": params.search_key,
            "limit": params.limit,
            "start": params.start,
        }
        if params.folder_id:
            query_params["folderId"] = params.folder_id

        data = await _api_request(
            "GET",
            f"/accounts/{params.account_id}/messages/search",
            params=query_params,
        )
        messages = data.get("data", [])
        if not messages:
            return f"No messages found matching '{params.search_key}'. Try a narrower field-prefix query (e.g. 'subject:keyword')."

        total = int(data.get("info", {}).get("searchResultCount", len(messages)))
        has_more = (params.start - 1 + len(messages)) < total
        next_start = params.start + len(messages) if has_more else None

        if params.response_format == ResponseFormat.JSON:
            return json.dumps(
                {
                    "total": total,
                    "count": len(messages),
                    "start": params.start,
                    "has_more": has_more,
                    "next_start": next_start,
                    "messages": messages,
                },
                indent=2,
            )

        lines = [
            f"# Search: '{params.search_key}' — {len(messages)} of {total} results",
            "",
        ]
        for msg in messages:
            subject = msg.get("subject", "(No Subject)")
            sender = msg.get("fromAddress", "Unknown")
            ts = _fmt_ts(msg.get("receivedTime", 0))
            mid = msg.get("messageId", "")
            fid = msg.get("folderId", "")
            unread_tag = " **[UNREAD]**" if not msg.get("isRead") else ""
            has_att = " 📎" if msg.get("hasAttachment") else ""
            lines.append(f"- **{subject}**{unread_tag}{has_att}")
            lines.append(f"  From: {sender} | Date: {ts} | ID: `{mid}` | Folder: `{fid}`")
        if has_more:
            lines.append(f"\n_More results available. Use start={next_start} to continue._")
        return "\n".join(lines)
    except Exception as e:
        if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 500:
            return (
                f"Error: Zoho Mail search API returned a 500 error for query '{params.search_key}'. "
                "This typically happens with overly broad or unsupported queries. "
                "Try a more specific field-prefix query, e.g. 'subject:keyword', "
                "'from:user@example.com', or 'in:sent'."
            )
        return _handle_error(e)


@mcp.tool(
    name="zohomail_get_message",
    annotations={
        "title": "Get Full Zoho Mail Message Content",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def zohomail_get_message(params: GetMessageInput) -> str:
    """Get the full content of a Zoho Mail message including subject, body, and metadata.

    Retrieves the complete email body (HTML preferred, falls back to plain text).
    Optionally also fetches raw RFC headers. To find message IDs, use
    zohomail_list_messages or zohomail_search_messages.

    Args:
        params (GetMessageInput): Contains account_id, folder_id, message_id,
            include_headers flag, and response_format.

    Returns:
        str: Full email including sender, recipients, subject, date, body, and
             optionally raw headers.

        Markdown example:
            # Email Message
            **Subject:** Q4 Budget Review
            **From:** boss@company.com
            **To:** me@example.com
            **Date:** 2024-03-15 10:30 UTC
            ## Body
            Hi Jason, please review the attached...

        JSON success schema:
        {
            "message": {"subject": str, "fromAddress": str, "htmlContent": str, ...},
            "headers": {...}  // only if include_headers=true
        }

    Examples:
        - Use when: "Read the email from my boss about the Q4 report"
        - Use when: Need to extract information from an email body
        - Don't use when: You only need a list of messages (use zohomail_list_messages)
    """
    try:
        content_data = await _api_request(
            "GET",
            f"/accounts/{params.account_id}/folders/{params.folder_id}"
            f"/messages/{params.message_id}/content",
        )
        msg = content_data.get("data", {})

        headers_data: dict = {}
        # Auto-fetch headers when toAddress is missing (common for sent messages where
        # the To field is only available in the raw RFC headers, not the summary data).
        needs_headers = params.include_headers or not msg.get("toAddress")
        if needs_headers:
            try:
                h_resp = await _api_request(
                    "GET",
                    f"/accounts/{params.account_id}/folders/{params.folder_id}"
                    f"/messages/{params.message_id}/header",
                )
                headers_data = h_resp.get("data", {})
            except Exception:
                pass  # Headers are optional; silently skip on error

        # Populate toAddress from raw headers if still missing
        if not msg.get("toAddress") and headers_data.get("To"):
            msg["toAddress"] = headers_data["To"]

        if params.response_format == ResponseFormat.JSON:
            result: dict = {"message": msg}
            if headers_data and params.include_headers:
                result["headers"] = headers_data
            return json.dumps(result, indent=2)

        lines = ["# Email Message", ""]
        lines.append(f"**Subject:** {msg.get('subject', '(No Subject)')}")
        lines.append(f"**From:** {msg.get('fromAddress', '')}")
        lines.append(f"**To:** {msg.get('toAddress', '')}")
        if msg.get("ccAddress"):
            lines.append(f"**CC:** {msg['ccAddress']}")
        lines.append(f"**Date:** {_fmt_ts(msg.get('receivedTime', 0))}")
        lines.append(f"**Message ID:** `{msg.get('messageId', '')}`")
        if msg.get("hasAttachment"):
            lines.append("**Attachments:** Yes — use zohomail_list_attachments to view them.")
        lines.extend(["", "## Body", ""])
        body = (
            msg.get("htmlContent")
            or msg.get("content")
            or msg.get("textContent")
            or "(No body content)"
        )
        lines.append(body)
        if headers_data and params.include_headers:
            lines.extend(["", "## Raw Headers", ""])
            for key, val in headers_data.items():
                lines.append(f"- **{key}:** {val}")
        return "\n".join(lines)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_send_email",
    annotations={
        "title": "Send a New Zoho Mail Email",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def zohomail_send_email(params: SendEmailInput) -> str:
    """Send a new email from a Zoho Mail account.

    Supports HTML or plain text body, multiple To/CC/BCC recipients, and
    pre-uploaded attachments. To include an attachment, first call
    zohomail_upload_attachment and pass the returned storeName, attachmentPath,
    and attachmentName to this tool.

    Args:
        params (SendEmailInput): Contains from_address, to_address, subject,
            content, optional cc/bcc, mail_format ('html'/'plaintext'), and
            optional attachment metadata lists.

    Returns:
        str: "Email sent successfully. Message ID: `<id>`" on success.
             "Error: <description>" on failure.

    Examples:
        - Use when: "Send an email to team@company.com with subject 'Meeting tomorrow'"
        - Use when: Sending an email with a PDF attachment (upload first, then send)
        - Don't use when: Replying to an existing thread (use zohomail_reply_email)
    """
    try:
        body: dict = {
            "fromAddress": params.from_address,
            "toAddress": params.to_address,
            "subject": params.subject,
            "content": params.content,
            "mailFormat": params.mail_format or "html",
        }
        if params.cc_address:
            body["ccAddress"] = params.cc_address
        if params.bcc_address:
            body["bccAddress"] = params.bcc_address

        if params.attachment_store_names:
            attachments = []
            store_names = params.attachment_store_names
            paths = params.attachment_paths or []
            names = params.attachment_names or []
            for i, store_name in enumerate(store_names):
                att: dict = {"storeName": store_name}
                if i < len(paths):
                    att["attachmentPath"] = paths[i]
                if i < len(names):
                    att["attachmentName"] = names[i]
                attachments.append(att)
            body["attachments"] = attachments

        data = await _api_request(
            "POST",
            f"/accounts/{params.account_id}/messages",
            json_data=body,
        )
        msg_id = data.get("data", {}).get("messageId", "unknown")
        return f"Email sent successfully. Message ID: `{msg_id}`"
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_reply_email",
    annotations={
        "title": "Reply to a Zoho Mail Message",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def zohomail_reply_email(params: ReplyEmailInput) -> str:
    """Reply to an existing Zoho Mail message, preserving the thread.

    Supports reply (to sender only) and reply-all. The subject and original
    message are threaded automatically by Zoho.

    Args:
        params (ReplyEmailInput): Contains account_id, message_id, from_address,
            content, reply_all (bool), optional subject override and cc_address.

    Returns:
        str: "Reply sent successfully. Message ID: `<id>`" on success.
             "Error: <description>" on failure.

    Examples:
        - Use when: "Reply to this email saying I'll attend the meeting"
        - Use when: "Reply all to the latest thread about the project update"
        - Don't use when: Starting a new email thread (use zohomail_send_email)
    """
    try:
        action = "replyall" if params.reply_all else "reply"
        body: dict = {
            "action": action,
            "fromAddress": params.from_address,
            "content": params.content,
        }
        if params.subject:
            body["subject"] = params.subject
        if params.cc_address:
            body["ccAddress"] = params.cc_address

        data = await _api_request(
            "POST",
            f"/accounts/{params.account_id}/messages/{params.message_id}",
            json_data=body,
        )
        msg_id = data.get("data", {}).get("messageId", "unknown")
        return f"Reply sent successfully. Message ID: `{msg_id}`"
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_forward_email",
    annotations={
        "title": "Forward a Zoho Mail Message",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def zohomail_forward_email(params: ForwardEmailInput) -> str:
    """Forward an existing Zoho Mail message to new recipients.

    The original message body is automatically included by Zoho. An optional
    additional note can be prepended in the forward.

    Args:
        params (ForwardEmailInput): Contains account_id, message_id, from_address,
            to_address, optional content, subject, and cc_address.

    Returns:
        str: "Email forwarded successfully. Message ID: `<id>`" on success.
             "Error: <description>" on failure.

    Examples:
        - Use when: "Forward this email to my manager sarah@company.com"
        - Use when: Sharing a received message with someone not on the original thread
        - Don't use when: Replying to the original sender (use zohomail_reply_email)
    """
    try:
        body: dict = {
            "action": "forward",
            "fromAddress": params.from_address,
            "toAddress": params.to_address,
        }
        if params.content:
            body["content"] = params.content
        if params.subject:
            body["subject"] = params.subject
        if params.cc_address:
            body["ccAddress"] = params.cc_address

        data = await _api_request(
            "POST",
            f"/accounts/{params.account_id}/messages/{params.message_id}",
            json_data=body,
        )
        msg_id = data.get("data", {}).get("messageId", "unknown")
        return f"Email forwarded successfully. Message ID: `{msg_id}`"
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_move_message",
    annotations={
        "title": "Move Zoho Mail Messages to Another Folder",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def zohomail_move_message(params: MoveMessageInput) -> str:
    """Move one or more Zoho Mail messages to a different folder.

    Useful for organizing mail into custom folders or archiving. Multiple
    messages can be moved in a single call.

    Args:
        params (MoveMessageInput): Contains account_id, a list of message_ids,
            and dest_folder_id.

    Returns:
        str: "Successfully moved N message(s) to folder `<id>`." on success.
             "Error: <description>" on failure.

    Examples:
        - Use when: "Move this email to my Archive folder"
        - Use when: "File these 3 emails into the 'Clients' folder"
        - Don't use when: Deleting messages (use zohomail_delete_message)
    """
    try:
        body = {
            "mode": "moveMessage",
            "messageId": params.message_ids,
            "destfolderId": params.dest_folder_id,
        }
        await _api_request(
            "PUT",
            f"/accounts/{params.account_id}/updatemessage",
            json_data=body,
        )
        count = len(params.message_ids)
        return f"Successfully moved {count} message(s) to folder `{params.dest_folder_id}`."
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_delete_message",
    annotations={
        "title": "Delete a Zoho Mail Message",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def zohomail_delete_message(params: DeleteMessageInput) -> str:
    """Delete a Zoho Mail message by moving it to Trash or permanently deleting it.

    By default (hard_delete=False) the message is moved to Trash and can be
    recovered. Set hard_delete=True only when permanent deletion is intended —
    this action is irreversible.

    Args:
        params (DeleteMessageInput): Contains account_id, folder_id, message_id,
            and hard_delete (bool, default False).

    Returns:
        str: Confirmation of the action on success, or "Error: <description>".

        Success examples:
            "Message `<id>` was moved to Trash successfully."
            "Message `<id>` was permanently deleted successfully."

    Examples:
        - Use when: "Delete this spam email" (leaves it in Trash)
        - Use when: "Permanently delete this message" (hard_delete=True)
        - Don't use when: You want to move a message to another folder (use zohomail_move_message)
    """
    try:
        query_params = {"hardDelete": "true"} if params.hard_delete else None
        await _api_request(
            "DELETE",
            f"/accounts/{params.account_id}/folders/{params.folder_id}"
            f"/messages/{params.message_id}",
            params=query_params,
        )
        action = "permanently deleted" if params.hard_delete else "moved to Trash"
        return f"Message `{params.message_id}` was {action} successfully."
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_list_attachments",
    annotations={
        "title": "List Attachments for a Zoho Mail Message",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def zohomail_list_attachments(params: ListAttachmentsInput) -> str:
    """List all attachments on a specific Zoho Mail message.

    Returns attachment IDs, file names, sizes, and MIME types. Use the
    attachment_id with zohomail_download_attachment to save a file locally.

    Args:
        params (ListAttachmentsInput): Contains account_id, folder_id,
            message_id, and response_format.

    Returns:
        str: List of attachments with IDs, names, types, and sizes.

        Markdown example:
            # Attachments
            - **report.pdf** (ID: `att_123`)
              Type: application/pdf | Size: 245.3 KB

        JSON example:
            {"attachments": [{"attachmentId": "att_123", "attachmentName": "report.pdf", ...}]}

        No attachments: "No attachments found for this message."

    Examples:
        - Use when: "What files are attached to this email?"
        - Use when: Preparing to download a specific attachment
        - Don't use when: You already know the attachment_id
    """
    try:
        data = await _api_request(
            "GET",
            f"/accounts/{params.account_id}/folders/{params.folder_id}"
            f"/messages/{params.message_id}/attachmentinfo",
        )
        attachments = data.get("data", {}).get("attachments", [])
        if not attachments:
            return "No attachments found for this message."

        if params.response_format == ResponseFormat.JSON:
            return json.dumps({"attachments": attachments}, indent=2)

        lines = ["# Attachments", ""]
        for att in attachments:
            name = att.get("attachmentName", "Unknown")
            aid = att.get("attachmentId", "")
            size = att.get("attachmentSize", 0)
            mime = att.get("attachmentType", "unknown")
            size_kb = round(int(size) / 1024, 1) if size else 0
            lines.append(f"- **{name}** (ID: `{aid}`)")
            lines.append(f"  Type: {mime} | Size: {size_kb} KB")
        return "\n".join(lines)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_download_attachment",
    annotations={
        "title": "Download a Zoho Mail Attachment",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def zohomail_download_attachment(params: DownloadAttachmentInput) -> str:
    """Download a specific Zoho Mail attachment and save it to a local file path.

    First use zohomail_list_attachments to get the attachment_id, then call
    this tool to save the file locally.

    Args:
        params (DownloadAttachmentInput): Contains account_id, folder_id,
            message_id, attachment_id, and save_path (absolute local path).

    Returns:
        str: "Attachment saved to `<path>` (<size> KB)." on success.
             "Error: <description>" on failure.

    Examples:
        - Use when: "Download the PDF from this email to /tmp/invoice.pdf"
        - Use when: User wants to save an email attachment for later use
        - Always call zohomail_list_attachments first to get the attachment_id
    """
    try:
        content = await _api_request(
            "GET",
            f"/accounts/{params.account_id}/folders/{params.folder_id}"
            f"/messages/{params.message_id}/attachments/{params.attachment_id}",
            raw_response=True,
        )
        save_dir = os.path.dirname(os.path.abspath(params.save_path))
        os.makedirs(save_dir, exist_ok=True)
        with open(params.save_path, "wb") as f:
            f.write(content)
        size_kb = round(len(content) / 1024, 1)
        return f"Attachment saved to `{params.save_path}` ({size_kb} KB)."
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="zohomail_upload_attachment",
    annotations={
        "title": "Upload a Local File as a Zoho Mail Attachment",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def zohomail_upload_attachment(params: UploadAttachmentInput) -> str:
    """Upload a local file to Zoho Mail to use as an attachment in a future email.

    Returns storeName, attachmentPath, and attachmentName. Pass these three
    values (as lists) to zohomail_send_email to attach the file to a message.

    Args:
        params (UploadAttachmentInput): Contains account_id, file_path (local
            absolute path), and optional file_name override.

    Returns:
        str: JSON with storeName, attachmentPath, and attachmentName.

        Success schema:
        {
            "storeName": str,       // pass to zohomail_send_email: attachment_store_names
            "attachmentPath": str,  // pass to zohomail_send_email: attachment_paths
            "attachmentName": str,  // pass to zohomail_send_email: attachment_names
            "message": str
        }

        Error: "Error: File not found at path '<path>'."
               "Error: <API error description>"

    Examples:
        - Use when: User wants to send an email with an attached file
        - Always call this before zohomail_send_email when attaching local files
        - Don't use when: You already have attachment metadata from a previous upload
    """
    try:
        if not os.path.exists(params.file_path):
            return f"Error: File not found at path '{params.file_path}'."

        file_name = params.file_name or os.path.basename(params.file_path)
        token = await _token_manager.get_access_token()
        headers = {"Authorization": f"Zoho-oauthtoken {token}"}
        url = (
            f"{_token_manager.api_base}/accounts/{params.account_id}/attachments"
        )

        with open(params.file_path, "rb") as f:
            file_content = f.read()

        async with httpx.AsyncClient() as client:
            response = await client.post(
                url,
                headers=headers,
                files={"attach": (file_name, file_content)},
                timeout=120.0,
            )
            response.raise_for_status()
            data = response.json()

        att = data.get("data", {})
        result = {
            "storeName": att.get("storeName", ""),
            "attachmentPath": att.get("attachmentPath", ""),
            "attachmentName": att.get("attachmentName", file_name),
            "message": (
                "Upload successful. Pass storeName, attachmentPath, and attachmentName "
                "as lists to zohomail_send_email."
            ),
        }
        return json.dumps(result, indent=2)
    except Exception as e:
        return _handle_error(e)


# ==============================================================================
# Entry Point
# ==============================================================================

if __name__ == "__main__":
    mcp.run()
