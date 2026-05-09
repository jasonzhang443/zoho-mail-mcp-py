# Zoho Mail MCP Server

An MCP server that connects Claude to Zoho Mail (the email platform). Supports reading, searching, sending, replying, forwarding, folder management, and attachments.

---

## Tools

| Tool | Description |
|------|-------------|
| `zohomail_list_accounts` | List all Zoho Mail accounts |
| `zohomail_list_folders` | List folders for an account |
| `zohomail_list_messages` | List messages in a folder (paginated) |
| `zohomail_search_messages` | Search messages by query |
| `zohomail_get_message` | Get full message content |
| `zohomail_send_email` | Send a new email |
| `zohomail_reply_email` | Reply or reply-all to a message |
| `zohomail_forward_email` | Forward a message |
| `zohomail_move_message` | Move messages to another folder |
| `zohomail_delete_message` | Delete or trash a message |
| `zohomail_list_attachments` | List attachments on a message |
| `zohomail_download_attachment` | Download an attachment to disk |
| `zohomail_upload_attachment` | Upload a local file as an attachment |

---

## Setup

### Step 1: Create a Zoho API Client

1. Go to [Zoho API Console](https://api-console.zoho.com/) and sign in.
2. Click **Add Client** > choose **Server-based Applications**.
3. Fill in the details and set the redirect URI to `http://localhost`.
4. After creation, copy the **Client ID** and **Client Secret**.

### Step 2: Get a Refresh Token

Zoho uses OAuth 2.0. You need a refresh token with the right scopes. Run the following steps once:

**Build the authorization URL** (replace `YOUR_CLIENT_ID` and use your region's domain):

```
https://accounts.zoho.com/oauth/v2/auth
  ?scope=ZohoMail.accounts.READ,ZohoMail.messages.ALL,ZohoMail.folders.ALL
  &client_id=YOUR_CLIENT_ID
  &response_type=code
  &access_type=offline
  &redirect_uri=http://localhost
```

Open this URL in a browser, authorize the app, and copy the `code` parameter from the redirect URL (e.g., `http://localhost/?code=1000.abc123...`).

**Exchange the code for tokens:**

```bash
curl -X POST "https://accounts.zoho.com/oauth/v2/token" \
  -d "code=YOUR_CODE" \
  -d "client_id=YOUR_CLIENT_ID" \
  -d "client_secret=YOUR_CLIENT_SECRET" \
  -d "redirect_uri=http://localhost" \
  -d "grant_type=authorization_code"
```

Copy the `refresh_token` from the response. It does not expire unless revoked.

> **Region note:** For EU accounts use `accounts.zoho.eu`, for India use `accounts.zoho.in`, etc.

### Step 3: Set Environment Variables

```bash
export ZOHO_CLIENT_ID="your_client_id"
export ZOHO_CLIENT_SECRET="your_client_secret"
export ZOHO_REFRESH_TOKEN="your_refresh_token"
export ZOHO_REGION="us"   # Options: us, eu, in, au, jp, ca
```

---

## Installation

```bash
cd zoho_mail_mcp
pip install -r requirements.txt
```

### Run Directly

```bash
python server.py
```

### Register with Claude Code (stdio)

Add to your `~/.claude.json` or Claude Code MCP config:

```json
{
  "mcpServers": {
    "zohomail": {
      "command": "python",
      "args": ["/path/to/zoho_mail_mcp/server.py"],
      "env": {
        "ZOHO_CLIENT_ID": "your_client_id",
        "ZOHO_CLIENT_SECRET": "your_client_secret",
        "ZOHO_REFRESH_TOKEN": "your_refresh_token",
        "ZOHO_REGION": "us"
      }
    }
  }
}
```

---

## Usage Examples

**Find your account ID first:**
> "List my Zoho Mail accounts"

**Read recent emails:**
> "Show me the last 10 emails in my Inbox"

**Search for messages:**
> "Search for emails from boss@company.com about Q4 report"

**Send an email:**
> "Send an email to team@company.com with subject 'Meeting tomorrow' and let them know it's at 2pm"

**Reply to an email:**
> "Reply to message ID 123456 saying I'll be there"

**Download an attachment:**
> "List the attachments on message 123456, then download the PDF to /tmp/report.pdf"

---

## OAuth Scopes Required

| Scope | Purpose |
|-------|---------|
| `ZohoMail.accounts.READ` | List accounts |
| `ZohoMail.messages.ALL` | Read, send, reply, forward, move, delete messages |
| `ZohoMail.folders.ALL` | List and manage folders |

---

## Rate Limits

Zoho Mail API allows **30 requests per minute**. The server handles rate limit errors gracefully with a descriptive message.
