# Room 76 — AI-Powered Zoom Poll Automator

Room 76 is a local web application that runs on your machine. It listens to your Zoom meeting audio in real time, generates accurate live transcripts locally using `whisper.cpp`, automatically creates context-aware multiple-choice polls using the local LLaMA 3.2 AI, and instantly pushes those polls directly into your Zoom meeting!

## Prerequisites

1. **Python 3.10+**
2. **Node.js & npm** (required to run `localtunnel` for your Zoom App)
3. **Ollama** installed locally (https://ollama.ai)
4. A **Zoom Pro/Business** account to create a Zoom OAuth App.

---

## 1. Installation

1. **Clone this repository:**
   ```bash
   git clone https://github.com/Shubhdix9/polll-.git
   cd polll-
   ```

2. **Pull the local AI model via Ollama:**
   ```bash
   ollama pull llama3.2
   ```

3. **Set up your environment variables:**
   Copy the example environment file:
   ```bash
   cp .env.example .env
   ```

---

## 2. Zoom OAuth App Setup (Special Auth)

Because we push polls directly into your live Zoom meetings, we must create a private Zoom OAuth App in your Zoom Developer account.

1. Go to the [Zoom App Marketplace](https://marketplace.zoom.us/) and Sign In.
2. In the top right, click **Develop > Build App**.
3. Choose **OAuth** (user-managed) and click **Create**.
4. **App Credentials:** You will see a `Client ID` and `Client Secret`. Copy these and paste them into your `.env` file!
5. **Scopes (Crucial Step):** Go to the "Scopes" tab on the left side of your Zoom App dashboard. You MUST add the following scopes:
   - `meeting:write:poll`
   - `meeting:write:poll:admin`
   - `meeting:read:poll`
   - `meeting:read:poll:admin`
6. **Redirect URIs:** Because Zoom requires an `https` URL to send authentication tokens to, we use `localtunnel` to create a secure tunnel to your local app.
   - Pick a unique subdomain name for your tunnel, e.g., `my-zoom-polls-123`.
   - Add this exactly as your Redirect URI in the Zoom App dashboard: `https://my-zoom-polls-123.loca.lt/oauth/callback`
   - Also add it to the "Add allow lists" section: `https://my-zoom-polls-123.loca.lt`
7. Finally, paste that exact same `REDIRECT_URI` into your `.env` file!

Your `.env` file should look like this:
```env
CLIENT_ID=your_zoom_client_id
CLIENT_SECRET=your_zoom_client_secret
REDIRECT_URI=https://my-zoom-polls-123.loca.lt/oauth/callback
LLAMA_HOST=http://localhost:11434/v1
```

---

## 3. How to Run It

You need to run TWO commands in TWO separate terminal windows.

**Terminal Window 1: Start the Unbreakable Tunnel**
This script keeps a permanent, crash-proof connection open so Zoom can communicate securely with your local app.
*(Note: It automatically reads your `REDIRECT_URI` from `.env` to claim your subdomain).*
```bash
python3 start_tunnel.py
```

**Terminal Window 2: Start the Web App**
This script installs any required Python packages, starts the Flask server, and automatically opens the UI in your web browser.
```bash
./start.sh
```

---

## 4. How to Use It

1. **Connect Zoom:** When the web UI opens (`https://your-subdomain.loca.lt`), click the **Connect Zoom** button on the home page. You will log in with your Zoom account and grant your custom app permission to post polls.
2. **Start Recording:** Go to the **Recorder** tab. Select your audio input device (use "MacBook Pro Microphone" if testing by yourself, or use a virtual audio cable like "BlackHole 2ch" to capture the voices of other participants).
3. **Dashboard:** Go to the **Live Dashboard**. The AI will automatically stream transcripts to your screen, write notes, and post polls straight to your active Zoom meeting every few minutes!
