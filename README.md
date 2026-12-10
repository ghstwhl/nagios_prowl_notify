# nagios_prowl_notify

Python script to add [Prowl](https://www.prowl.app/) push notifications to Nagios.

## About

**Nagios** is an industry-standard open-source monitoring system that watches servers, networks, and applications for problems. When issues occur, Nagios can alert administrators through various notification methods.

**nagios_prowl_notify.py** provides a cheap and easy way to receive Nagios alerts as push notifications on your devices through the [Prowl](https://www.prowl.app/) service. Push notifications arrive instantly, providing **more immediate notifications than email**, which can be delayed or filtered to spam folders. Push notifications should be used **alongside email** for a comprehensive alerting strategy.

## Why Push Notifications?

Push notifications complement email alerts by offering several advantages:

- **Instant delivery** - Notifications appear immediately on your device's lock screen
- **Always visible** - Harder to miss than emails that can get buried in your inbox
- **Priority levels** - Critical alerts can be sent with high or emergency priority
- **Quiet hours** - Configure when you want to receive audible alerts vs. silent badge updates
- **Smart redirections** - Tap a notification to open relevant dashboards or monitoring URLs
- **Battery efficient** - Native push notifications don't drain battery like polling apps

## Prowl Benefits

Using Prowl with Nagios provides:

- **Free tier available** - Prowl now uses a subscription model. The free plan includes 100 notifications per day; paid subscription plans (Plus, Pro, and Max) raise the daily limit and history retention. There is no one-time or lifetime purchase option.
- **Multi-device support** - Receive alerts on all your devices
- **Flexible priority system** - Emergency alerts can break through Do Not Disturb mode
- **Beautiful interface** - Clean, organized list of notifications
- **Powerful API** - Easy integration with custom monitoring scripts
- **Redundant delivery** - Works alongside email for critical alert redundancy

## Requirements

- Python 3.6 or later (the script uses only the standard library)
- A Prowl account and API key from [prowl.app](https://www.prowl.app/)
- Nagios Core (3.x or 4.x)

## Installation

Copy the script somewhere Nagios can execute it and make it executable:

```bash
sudo install -m 755 nagios_prowl_notify.py /usr/local/bin/nagios_prowl_notify.py
```

## Command-line reference

```text
nagios_prowl_notify.py {host,service} [options]
```

A subcommand (`host` or `service`) is required, and every option below is required except `--url`. Run the script with `--help` (or `host --help` / `service --help`) for the built-in reference. `--version` prints the script version and exits; it can be used without a subcommand.

### Common options

| Option | Description | Nagios macro |
|---|---|---|
| `--apikey APIKEY` | Prowl API key(s) of the recipient; separate multiple keys with commas | `$CONTACTPAGER$` |
| `--notificationtype TYPE` | Notification type, e.g. `PROBLEM`, `RECOVERY`, `ACKNOWLEDGEMENT` | `$NOTIFICATIONTYPE$` |
| `--datetime DATETIME` | Date and time of the event | `$LONGDATETIME$` |
| `--url URL` | Optional URL to open when the notification is tapped | — |

### `host` options

In addition to the common options:

| Option | Description | Nagios macro |
|---|---|---|
| `--hostname NAME` | Host name | `$HOSTNAME$` |
| `--hoststate STATE` | Host state, e.g. `UP`, `DOWN`, `UNREACHABLE` | `$HOSTSTATE$` |
| `--hostaddress ADDRESS` | Host address or IP | `$HOSTADDRESS$` |
| `--hostoutput OUTPUT` | Host check output | `$HOSTOUTPUT$` |

### `service` options

In addition to the common options:

| Option | Description | Nagios macro |
|---|---|---|
| `--servicedesc DESC` | Service description | `$SERVICEDESC$` |
| `--hostalias ALIAS` | Host alias | `$HOSTALIAS$` |
| `--hostaddress ADDRESS` | Host address or IP | `$HOSTADDRESS$` |
| `--servicestate STATE` | Service state, e.g. `OK`, `WARNING`, `CRITICAL`, `UNKNOWN` | `$SERVICESTATE$` |
| `--serviceoutput OUTPUT` | Service check output | `$SERVICEOUTPUT$` |

## API behavior

The script uses Prowl's v2 JSON API at `https://api.prowl.app/2/add`.

- Transient failures (network errors, HTTP 429/5xx, or a per-key `server_error`) are retried up to 3 total attempts, with 1-second and 2-second backoff. The whole send is capped at 10 seconds (5 seconds per attempt). All attempts for one notification reuse the same `Idempotency-Key`.
- Definitive failures (invalid key, validation error) are reported immediately with Prowl's error detail and exit 1.
- Prowl limits requests to 1,000 per hour per source IP. A Prowl provider key raises that cap.

## Nagios configuration

The script is configured as a Nagios contact notification command. The Prowl API key is stored in the contact's `pager` field (`$CONTACTPAGER$`), which is otherwise unused here.

### 1. Define the notification commands

Add both commands to `commands.cfg` (or any Nagios object configuration file), adjusting the script path if you installed it elsewhere:

```cfg
define command {
    command_name  notify-host-by-prowl
    command_line  /usr/local/bin/nagios_prowl_notify.py host \
                  --apikey "$CONTACTPAGER$" \
                  --notificationtype "$NOTIFICATIONTYPE$" \
                  --hostname "$HOSTNAME$" \
                  --hoststate "$HOSTSTATE$" \
                  --hostaddress "$HOSTADDRESS$" \
                  --hostoutput "$HOSTOUTPUT$" \
                  --datetime "$LONGDATETIME$"
}

define command {
    command_name  notify-service-by-prowl
    command_line  /usr/local/bin/nagios_prowl_notify.py service \
                  --apikey "$CONTACTPAGER$" \
                  --notificationtype "$NOTIFICATIONTYPE$" \
                  --servicedesc "$SERVICEDESC$" \
                  --hostalias "$HOSTALIAS$" \
                  --hostaddress "$HOSTADDRESS$" \
                  --servicestate "$SERVICESTATE$" \
                  --serviceoutput "$SERVICEOUTPUT$" \
                  --datetime "$LONGDATETIME$"
}
```

> **Note:** Each `\` must be the last character on its line (no trailing spaces). To keep everything on one line instead, just remove the backslash-newline pairs.

To make a notification open a page when tapped, add an optional `--url` line inside the `command_line`, keeping the `\` continuations consistent. For example:

```cfg
# In the host command
--url "https://nagios.example.com/nagios/cgi-bin/status.cgi?host=$HOSTNAME$" \

# In the service command
--url "https://nagios.example.com/nagios/cgi-bin/extinfo.cgi?type=2&host=$HOSTNAME$&service=$SERVICEDESC$" \
```

Nagios expands the `$...$` macros before the script runs. URL-encode any macro value that can contain spaces.

### 2. Wire the commands into a contact

```cfg
define contact {
    contact_name                    nagiosadmin
    alias                           Nagios Admin
    email                           nagiosadmin@example.com
    pager                           YOUR_PROWL_API_KEY
    host_notification_commands      notify-host-by-prowl
    service_notification_commands   notify-service-by-prowl
    host_notification_options       d,u,r,f,s
    service_notification_options    w,u,c,r,f,s
    host_notification_period        24x7
    service_notification_period     24x7
}
```

Replace `YOUR_PROWL_API_KEY` with an API key from your [prowl.app](https://www.prowl.app/) account.

### 3. Validate and reload

```bash
sudo nagios -v /usr/local/nagios/etc/nagios.cfg
```

Confirm the output reports `Total Errors: 0`, then restart or reload Nagios.

### Manual test

```bash
/usr/local/bin/nagios_prowl_notify.py service \
    --apikey YOUR_PROWL_API_KEY \
    --notificationtype PROBLEM \
    --servicedesc HTTP \
    --hostalias webserver01 \
    --hostaddress 192.168.1.10 \
    --servicestate CRITICAL \
    --serviceoutput "HTTP CRITICAL - Connection refused" \
    --datetime "$(date)"
```

## References

- [Prowl website](https://www.prowl.app/)
- [Prowl API Documentation](https://www.prowl.app/api)
- [Prowl iOS App](https://itunes.apple.com/us/app/prowl-easy-push-notifications/id320876271?mt=8)
- [Nagios Contact Configuration](https://assets.nagios.com/downloads/nagioscore/docs/nagioscore/3/en/objectdefinitions.html#contact)
- [Nagios Command Definitions](https://assets.nagios.com/downloads/nagioscore/docs/nagioscore/3/en/objectdefinitions.html#command)
