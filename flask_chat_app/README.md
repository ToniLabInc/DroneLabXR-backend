# flask_chat_app

Flask + Socket.IO application used by professors to supervise active game sessions.

## Responsibilities

- Moodle-first access landing page
- SSO bridge endpoint (`/sso-login`) from DLXR API LTI launch
- Session-first dashboard UI (`/dashboard`)
- Session list proxy endpoint (`/api/sessions`) for dashboard use
- Real-time session checker endpoint (`/api/check-session`) for synchronized logouts
- Real-time chat signaling via Socket.IO
- HLS playback for active gameplay stream

## Moodle Session Synchronization

The dashboard continuously checks the validity of the user's Moodle session via the `/api/check-session` endpoint.
- During LTI launch (`/sso-login`), the app captures the `MoodleSession` cookie and saves it locally as `dlxr_moodle_session`.
- The dashboard polls `/api/check-session` every 5 seconds.
- If the current `MoodleSession` cookie differs from the locally saved `dlxr_moodle_session` (e.g., if the user logged out from Moodle), the endpoint returns `401 Unauthorized`.
- The dashboard immediately displays a full-screen "Session Expired" overlay, requiring the user to re-launch from Moodle.

## Session-First Dashboard Flow

1. Professor launches from Moodle and lands on `/dashboard`.
2. Dashboard fetches available sessions through Flask endpoint:
   - `GET /api/sessions?limit=100&include_completed=true`
3. Professor selects a session from the list.
4. App switches chat room to `session_<session_id>` and opens stream key `session_<session_id>`.

## Socket.IO Events

### Client -> Server

- `join`
  - payload: `{ room, username, token }`
- `switch_room`
  - payload: `{ old_room, new_room, token }`
- `send_message`
  - payload: `{ room, msg, username, token }`

### Server -> Client

- `server_boot`
- `room_switched`
- `message`
  - payload: `{ msg, room }`

## Environment Variables

- `DLXR_API_BASE` (default `http://dlxr_api:8000`)
- `MOODLE_URL`
- `MEDIAMTX_HLS_BASE`
- `ALLOW_DIRECT_CHAT_LOGIN` (default false)
- `FLASK_SECRET`

## Notes

- Authentication for dashboard and socket events is token-based via DLXR API `/auth/me`.
- Direct login endpoint exists for debug mode but default flow is Moodle-first.
