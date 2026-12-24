# Claude Usage for SwiftBar

A [SwiftBar](https://swiftbar.app) plugin that shows your Claude plan usage in the macOS menu bar as two small gauges: the current 5-hour session and the weekly limit. Click it for the details.

<div style="width: 100%; text-align: center;"><img src="screenshots/dropdown.png" width="320" alt="The dropdown menu"></div>

## Disclaimers

> [!WARNING]  
> If you come across this project, please be advised that it was entirely vibecoded for my own personal use. I do not offer support for it nor take responsibility for any damage that might be incurred by its use. Thank you. 

This is an unofficial project. It isn't affiliated with or endorsed by Anthropic or SwiftBar. "Claude" and "Claude Code" are trademarks of Anthropic.

## Features

- **Two gauges in the menu bar:** the left one is the current 5-hour session and the right one is the weekly limit (all models).
- **Pace tick:** the thin line on each gauge shows how much of that time window has passed. If the coloured part is past the tick, you're using your limit faster than an even pace.
- **Colour by level:** green, yellow, orange and red as usage goes up. You can also use one colour of your choice for the gauges (see [Settings](#settings)).
- **Dropdown with details:** a bar for each limit, including per-model weekly limits and extra usage when your account has them, when each one resets, and how far ahead of or under an even pace you are.
- **Warnings in the menu bar:** if the login runs out or the data gets old, the gauges change colour and show an exclamation mark (see [Warning states](#warning-states)).
- **Light and dark mode:** the gauges adapt to the menu bar.
- **No dependencies:** a single Python file that uses only the standard library.

## Requirements

- macOS with [SwiftBar](https://swiftbar.app) (`brew install --cask swiftbar`).
- `python3` at `/usr/bin/python3`. It comes with the Xcode Command Line Tools (`xcode-select --install`), which Homebrew also needs.
- A Claude Pro or Max plan, with the [Claude Code](https://claude.com/claude-code) CLI installed and logged in (`claude`, then `/login`). The plugin reads Claude Code's login, so the Claude desktop app alone isn't enough.

## Installation

1. Download `claude-usage.5m.py` into your SwiftBar plugin folder and make it executable:

   ```sh
   curl -fsSL -o "$(defaults read com.ameba.SwiftBar PluginDirectory)/claude-usage.5m.py" https://raw.githubusercontent.com/FatherOfAlways/swiftbar-claude-usage/main/claude-usage.5m.py && chmod +x "$(defaults read com.ameba.SwiftBar PluginDirectory)/claude-usage.5m.py"
   ```

2. The first time it runs, macOS asks whether `security` may use the "Claude Code-credentials" Keychain item. Choose **Always Allow**.

The `5m` in the file name tells SwiftBar to refresh every 5 minutes. You can rename the file to change the interval (for example `claude-usage.10m.py`), but I wouldn't go much lower than 5 minutes.

## Reading the gauges

| Gauge | Dark | Light |
|---|---|---|
| Normal | <img src="screenshots/normal-dark.png" width="70"> | <img src="screenshots/normal-light.png" width="70"> |
| Monochrome | <img src="screenshots/monochrome-dark.png" width="70"> | <img src="screenshots/monochrome-light.png" width="70"> |

### Warning states

| State | Dark | Light | What to do |
|---|---|---|---|
| **Red:** login missing, expired or rejected | <img src="screenshots/login-dark.png" width="70"> | <img src="screenshots/login-light.png" width="70"> | Run `claude` in Terminal. That refreshes the login, and the gauges come back at the next refresh. |
| **Orange:** the data is more than 30 minutes old (network problem or rate limiting) | <img src="screenshots/stale-dark.png" width="70"> | <img src="screenshots/stale-light.png" width="70"> | Usually nothing. It clears once a refresh succeeds. |

While a warning shows, the gauges keep the last known values, and the dropdown says what went wrong and when the data is from.

## Settings

The settings are at the top of the file:

| Setting | Default | What it does |
|---|---|---|
| `SHOW_PERCENT_TEXT` | `False` | Show the percentages next to the gauges |
| `SHOW_PACE_TICK` | `True` | Show the elapsed-time tick on the gauges |
| `GAUGE_PT` | `20` | Gauge diameter in points. The menu bar is about 24 pt tall. |
| `GAUGE_THICKNESS_PT` | `4.0` | Ring thickness in points |
| `GAUGE_GAP_PT` | `6` | Space between the two gauges in points |
| `MONOCHROME` | `False` | Draw the menu bar gauges in one colour. The dropdown keeps the level colours. |
| `MONOCHROME_COLOR` | `#017AFF` | The colour used when `MONOCHROME` is on |
| `STALE_AFTER_MIN` | `30` | How old the data can get, in minutes, before the orange warning shows |
| `WARN_AUTH_COLOR` | `#FF3B30` | Colour of the login warning |
| `WARN_STALE_COLOR` | `#FF9500` | Colour of the old-data warning |

## How it works

- The plugin reads the OAuth access token that Claude Code keeps in the macOS Keychain, under "Claude Code-credentials". If that item isn't there, it tries `~/.claude/.credentials.json` instead.
- It requests `https://api.anthropic.com/api/oauth/usage`, the same endpoint Claude Code's `/usage` command uses, and draws the gauges from the result.
- **It only reads the token.** It never refreshes it or writes anything to the Keychain, so it can't interfere with Claude Code's own login. The downside is that the token expires a few hours after you last used Claude Code. When it does, you'll see the red warning until you run `claude` again.
- The last good response is cached in `~/Library/Caches/swiftbar-claude-usage.json`, so a failed refresh still shows the last values. The token is never stored there. The only server the plugin talks to is `api.anthropic.com`.
- The usage endpoint isn't officially documented, so it could change without notice.

## Troubleshooting

To see what the plugin prints, without the image data, run:

```sh
"$(defaults read com.ameba.SwiftBar PluginDirectory)/claude-usage.5m.py" | sed 's/image=[^ ]*//'
```

- **"No Claude Code login in Keychain":** log in to the Claude Code CLI with `claude` and then `/login`.
- **"Login token expired":** run `claude` in Terminal once.
- **Nothing shows up in the menu bar:** check that the file is executable (`chmod +x`) and that its name still ends in `.5m.py`, or another interval.