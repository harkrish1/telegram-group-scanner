# Telegram Group Forwarder

This script signs in with your own Telegram account, watches one group, and forwards only the messages that:

- are not sent by `Group Help`
- do not contain `NA` as a standalone word

You do not need to be an admin, but the Telegram account used by the script must already be a member of the group.

## Setup

1. Create and activate a virtual environment.
2. Install the dependencies:

```bash
pip install -r requirements.txt
```

3. Copy the example environment file and fill in your values:

```bash
cp .env.example .env
```

Required values:

- `API_ID` and `API_HASH`: from https://my.telegram.org
- `PHONE_NUMBER`: your Telegram phone number in international format
- `BOT_TOKEN`: from BotFather for the bot that should notify you
- `SOURCE_CHAT`: the group username, invite link, exact title, or numeric chat ID

Optional values:

- `BOT_CHAT_ID`: your private chat ID with the bot. If omitted, the script tries to find it from the bot's recent updates after you send `/start` to the bot once.
- `SESSION_NAME`: Telethon session filename. Default: `telegram_forwarder`

## Run

```bash
python3 telegram_group_forwarder.py
```

To find the `SOURCE_CHAT` value for your account:

```bash
python3 telegram_group_forwarder.py --list-chats
```

Use the printed `id=...` value for the target group. That is the most reliable option, especially for private groups.

To send the monitoring message immediately and exit:

```bash
python3 telegram_group_forwarder.py --send-status-now
```

This sends the message through your bot. Before using it, open the bot in Telegram and send `/start` once.

When the watcher is running normally, it also sends that same message every day at `8:00 AM`, `12:00 PM`, and `5:00 PM` in `America/Chicago`.

On the first run, Telethon will prompt for the login code and your 2FA password if your account uses it. After that, it keeps the session in a local `.session` file and will continue watching until you stop the process.

## Run Continuously With launchd

This Mac is configured to run the watcher with `launchd` using the `visa` conda environment Python:

```bash
/Users/harshitkrishnakumar/anaconda3/envs/visa/bin/python
```

The launch agent plist lives here:

```bash
~/Library/LaunchAgents/com.harshit.telegram-group-forwarder.plist
```

The project also keeps a copy here:

```bash
/Users/harshitkrishnakumar/Projects/visa check/com.harshit.telegram-group-forwarder.plist
```

To install or reinstall the agent:

```bash
mkdir -p ~/Library/LaunchAgents
cp "/Users/harshitkrishnakumar/Projects/visa check/com.harshit.telegram-group-forwarder.plist" ~/Library/LaunchAgents/com.harshit.telegram-group-forwarder.plist
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.harshit.telegram-group-forwarder.plist 2>/dev/null
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.harshit.telegram-group-forwarder.plist
launchctl kickstart -k gui/$(id -u)/com.harshit.telegram-group-forwarder
```

Useful `launchd` commands:

```bash
launchctl print gui/$(id -u)/com.harshit.telegram-group-forwarder
tail -f /tmp/telegram-group-forwarder.err.log
tail -f /tmp/telegram-group-forwarder.out.log
launchctl kickstart -k gui/$(id -u)/com.harshit.telegram-group-forwarder
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.harshit.telegram-group-forwarder.plist
```

Current log files:

```bash
/tmp/telegram-group-forwarder.err.log
/tmp/telegram-group-forwarder.out.log
```

## Notes

- `SOURCE_CHAT` works best as a numeric chat ID for private groups.
- Matching messages are sent only through the bot. Nothing is forwarded to Saved Messages.
- The forwarding target, filters, and bot notification schedule are hardcoded near the top of `telegram_group_forwarder.py`.
- The status message schedule and timezone are also hardcoded near the top of `telegram_group_forwarder.py`.
- The filter checks `NA` as a whole word, so words like `CANADA` do not get blocked.
- If you want this to survive reboots, run it under a process manager such as `launchd`, `systemd`, or `pm2`.
