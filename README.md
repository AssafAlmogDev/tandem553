# Tandem553: Windows computer use MCP server for Claude

Let Claude control your Windows PC with **its own mouse, on its own screen**, while you keep using yours. Claude can see, click, type, scroll and drag in desktop apps and browsers. You watch it live, chat with it, and step in whenever you want.

![Tandem553 showing Claude's live screen with its blue mouse, next to the chat](docs/app.png)

## What it does

- **A separate mouse.** Claude has its own glowing cursor that moves in smooth, natural curves. Your mouse and keyboard stay free.
- **A separate screen.** Apps and websites that Claude uses open in a live view. You can click, type and paste there too, with your real keyboard.
- **Opens anything.** Programs, Store apps, files and folders open on Claude's screen, and so does whatever is opened from them.
- **Works with minimized apps.** Bring any open or minimized window to Claude's screen, and give it back when you are done.
- **Chat while it works.** Write to Claude at any time. It reads your message at its next step.
- **Requests that wait for you.** When Claude needs permission or help, such as signing in, a request appears on your screen and stays until you answer. Open the note under the buttons to answer "yes, but..." or "no, but...".
- **AFK mode.** Leaving the PC? Turn it on and every question from Claude is allowed automatically, until you turn it off or restart the app.
- **Pause and Stop.** Hold Claude where it is, or end its work.
- **Settings.** Change the mouse size, glow, color and speed, choose Claude's browser, and write your own rules.

| Requests | Settings |
|---|---|
| ![A request to send an email, with a note that turns the answer into yes, but only to Dana](docs/request.png) | ![Settings for the mouse, browser and rules](docs/settings.png) |

## Why Claude gets a full-size browser

Many AI tools drive a tiny or hidden browser. Tandem553 uses a normal, full-size one on purpose, so the AI works in an environment **you can see, understand and edit**. You see the same page Claude sees, and you can take over at any point.

It starts with your default browser, using a separate profile, so Claude does not get your tabs or sign-ins unless you sign in there. Claude cannot take the browser you are using; only you can hand it over.

## Install

You need Windows 10 or 11 and [Python 3.10 or newer](https://www.python.org/downloads/).

1. Download the ZIP from the [latest release](../../releases/latest) and unzip it.
2. Open **Tandem553.bat**. The first time, it installs what it needs into its own folder, then shows a short tour.

## Use it

**With a prompt, no setup:** press **Copy prompt**, paste it into a new chat in the Code tab of the Claude desktop app (or in Claude Code), add your task and send it.

**As an MCP server:** run this in the folder, and add the result to the settings of your MCP client:

```powershell
.venv\Scripts\python.exe server.py --config
```

## MCP tools

| On Claude's own screen | |
|---|---|
| `ai_open` `ai_apps` `ai_browser` `ai_take` `ai_release` | Open apps, files, folders and websites, bring windows over, give them back |
| `ai_screenshot` `ai_read` `ai_elements` `ai_wait_for` | See the screen, read text, find buttons, wait for something |
| `ai_click` `ai_drag` `ai_scroll` `ai_type` `ai_keys` | Mouse and keyboard |
| `ai_press` `ai_menu` | Press a button or choose a menu item by name |
| `ai_ask` `ai_request` `ai_say` `ai_listen` | Permission, help and chat |

| On your real screen | |
|---|---|
| `screenshot` `click` `drag` `scroll` `type_text` `press_keys` and more | For apps that do not react in the background, and for dragging files between windows |
| `list_windows` `window` `open_item` `get_clipboard` `set_clipboard` | Windows, apps and clipboard |

`run_steps` runs several tools in one call.

## Safety

This gives an AI real control of your computer. Please read this part.

- **Emergency stop for your real mouse:** push it into the top-left corner of the main screen. **Stop** in the app ends everything.
- Claude sees whatever is on the screens it looks at. Close private things first.
- The rules, such as asking before sending or deleting, are instructions to the AI. They are not a hard block, so keep an eye on it.
- **AFK mode allows everything Claude asks for**, including sending, buying and deleting. Use it only for tasks where that is fine.
- Claude's own app windows cannot be moved to its screen, so it cannot answer its own permission prompts there.
- Everything runs on your PC. Tandem553 has no server and collects nothing. What Claude looks at goes to the AI service you use.

## Known limits

- Some apps ignore background input, mainly games and some drawing apps. Claude then has to use your real mouse.
- Apps running as administrator, and Windows' own admin prompts, cannot be controlled.
- Dragging files from one app to another needs the real mouse.
- Only one main monitor setup has been tested so far. Reports are welcome.

## How it works

Windows has only one real mouse. Tandem553 places Claude's windows just outside your monitors, draws them live in the app, and sends mouse and keyboard messages straight to those windows. [server.py](server.py) holds the MCP server and the command line, and [screen.py](screen.py) holds the app.

## License

[MIT](LICENSE). An independent project, not made or endorsed by Anthropic. Claude is a trademark of Anthropic.
