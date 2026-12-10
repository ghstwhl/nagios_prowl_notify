#!/usr/bin/env python3
"""
Nagios notification script using the Prowl API.
Replaces the default email notification commands.

The Prowl API key should be stored in the Nagios contact's 'pager' field
($CONTACTPAGER$), as it is not used for its original purpose here.

See README.md for the complete command-line reference and examples of the
Nagios command and contact definitions.
"""

import argparse
import http.client
import json
import sys
import time
import urllib.request
import urllib.error
import uuid

PROWL_API_URL = 'https://api.prowl.app/2/add'
APPLICATION   = 'Nagios'
__version__   = '1.1.0'
REQUEST_TIMEOUT = 5
TOTAL_TIMEOUT = 10
MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 1

# Prowl priority scale: very_low, moderate, normal, high, emergency
PRIORITY_BY_STATE = {
    'DOWN':              'high',
    'CRITICAL':          'high',
    'WARNING':           'normal',
    'UNKNOWN':           'normal',
    'UP':                'moderate',
    'OK':                'moderate',
}

PRIORITY_BY_NOTIFICATION_TYPE = {
    'PROBLEM':           'high',
    'RECOVERY':          'moderate',
    'ACKNOWLEDGEMENT':   'normal',
    'FLAPPINGSTART':     'normal',
    'FLAPPINGSTOP':      'moderate',
    'FLAPPINGDISABLED':  'moderate',
    'DOWNTIMESTART':     'moderate',
    'DOWNTIMEEND':       'moderate',
    'DOWNTIMECANCELLED': 'moderate',
}


def get_priority(notification_type, state):
    """Determine Prowl priority from state first, then notification type."""
    priority = PRIORITY_BY_STATE.get(state.upper())
    if priority is None:
        priority = PRIORITY_BY_NOTIFICATION_TYPE.get(notification_type.upper(), 'normal')
    return priority


class ProwlError(Exception):
    """A notification could not be sent."""
    retryable = False


class ProwlRetryableError(ProwlError):
    """A transient failure that may succeed on retry."""
    retryable = True


def split_api_keys(raw):
    """Split a comma-separated API key list, trimming whitespace."""
    return [key.strip() for key in raw.split(',') if key.strip()]


def _format_problem(error):
    """Extract a readable message from Prowl's JSON Problem body."""
    try:
        problem = json.loads(error.read())
    except (OSError, ValueError, http.client.HTTPException):
        return ''
    if not isinstance(problem, dict):
        return ''
    parts = [str(problem[key]) for key in ('title', 'detail') if problem.get(key)]
    if problem.get('code'):
        parts.append(f'({problem["code"]})')
    return ' - '.join(parts)


def _parse_response(body):
    """Validate a successful v2 response, raising on delivery errors."""
    try:
        result = json.loads(body)
        notifications = result['notifications']
    except (ValueError, TypeError, KeyError):
        raise ProwlError('invalid response from Prowl API')
    if not isinstance(notifications, list) or not notifications:
        raise ProwlError('invalid response from Prowl API')

    errors = []
    retryable = False
    for notification in notifications:
        if not isinstance(notification, dict):
            raise ProwlError('invalid response from Prowl API')
        if notification.get('status') == 'sent':
            continue
        key = notification.get('apikey', 'unknown key')
        error = notification.get('error', 'unknown error')
        errors.append(f'{key}: {error}')
        if error == 'server_error':
            retryable = True
    if not errors:
        return
    message = '; '.join(errors)
    if retryable:
        raise ProwlRetryableError(message)
    raise ProwlError(message)


def _post(data, idempotency_key, timeout=REQUEST_TIMEOUT):
    """POST a JSON payload to the Prowl v2 API."""
    request = urllib.request.Request(
        PROWL_API_URL,
        data=data,
        method='POST',
        headers={
            'Content-Type': 'application/json',
            'Idempotency-Key': idempotency_key,
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        problem = _format_problem(error)
        message = f'HTTP {error.code} {error.reason}'
        if problem:
            message = f'{message}: {problem}'
        if error.code == 429 or 500 <= error.code <= 599:
            raise ProwlRetryableError(message)
        raise ProwlError(message)
    except OSError as error:
        raise ProwlRetryableError(f'connection error: {error}')
    except http.client.HTTPException as error:
        raise ProwlRetryableError(f'connection error: {error}')

    if status != 200:
        raise ProwlError(f'HTTP {status}')
    _parse_response(body)


def send_prowl(apikeys, event, description, priority='normal', url=None):
    """POST a notification to the Prowl API."""
    payload = {
        'apikeys':     apikeys,
        'application': APPLICATION,
        'event':       event,
        'description': description,
        'priority':    priority,
    }
    if url:
        payload['url'] = url

    data = json.dumps(payload).encode('utf-8')
    idempotency_key = str(uuid.uuid4())

    deadline = time.monotonic() + TOTAL_TIMEOUT
    last_error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            _post(data, idempotency_key,
                  timeout=min(REQUEST_TIMEOUT, remaining))
            return
        except ProwlError as error:
            if not error.retryable:
                print(f'Prowl API error: {error}', file=sys.stderr)
                raise SystemExit(1)
            last_error = error
            if attempt < MAX_ATTEMPTS:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(RETRY_DELAY_SECONDS * attempt, remaining))

    if last_error is None:
        last_error = 'timeout budget exhausted'
    print(f'Prowl API error: {last_error}', file=sys.stderr)
    raise SystemExit(1)


def build_common_args():
    """Shared argument parser used as a parent for both subcommands."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--apikey',           required=True,
                        help='Prowl API key(s) ($CONTACTPAGER$), comma-separated for multiple')
    common.add_argument('--notificationtype', required=True, help='$NOTIFICATIONTYPE$')
    common.add_argument('--datetime',         required=True, help='$LONGDATETIME$')
    common.add_argument('--url', help='URL to open when the notification is tapped')
    return common


def main():
    parser = argparse.ArgumentParser(
        description='Send Nagios notifications via Prowl',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--version', action='version',
                        version=f'%(prog)s {__version__}')
    parser._positionals.title = (
        'positional arguments (use with -h for more detail)'
    )
    subparsers = parser.add_subparsers(dest='type')
    common = build_common_args()

    # ── host subcommand ────────────────────────────────────────────────────────
    host_parser = subparsers.add_parser('host', parents=[common],
                                        help='Send a host alert notification')
    host_parser.add_argument('--hostname',    required=True, help='$HOSTNAME$')
    host_parser.add_argument('--hoststate',   required=True, help='$HOSTSTATE$')
    host_parser.add_argument('--hostaddress', required=True, help='$HOSTADDRESS$')
    host_parser.add_argument('--hostoutput',  required=True, help='$HOSTOUTPUT$')

    # ── service subcommand ─────────────────────────────────────────────────────
    svc_parser = subparsers.add_parser('service', parents=[common],
                                       help='Send a service alert notification')
    svc_parser.add_argument('--servicedesc',   required=True, help='$SERVICEDESC$')
    svc_parser.add_argument('--hostalias',     required=True, help='$HOSTALIAS$')
    svc_parser.add_argument('--hostaddress',   required=True, help='$HOSTADDRESS$')
    svc_parser.add_argument('--servicestate',  required=True, help='$SERVICESTATE$')
    svc_parser.add_argument('--serviceoutput', required=True, help='$SERVICEOUTPUT$')

    args = parser.parse_args()

    if args.type is None:
        parser.print_usage(sys.stderr)
        sys.exit(2)

    apikeys = split_api_keys(args.apikey)
    if not apikeys:
        parser.error('--apikey must contain at least one API key')

    if args.type == 'host':
        event = (
            f'** {args.notificationtype} Host Alert: '
            f'{args.hostname} is {args.hoststate} **'
        )
        description = (
            f'***** Nagios *****\n\n'
            f'Notification Type: {args.notificationtype}\n'
            f'Host: {args.hostname}\n'
            f'State: {args.hoststate}\n'
            f'Address: {args.hostaddress}\n'
            f'Info: {args.hostoutput}\n\n'
            f'Date/Time: {args.datetime}'
        )
        priority = get_priority(args.notificationtype, args.hoststate)

    else:  # service
        event = (
            f'** {args.notificationtype} Service Alert: '
            f'{args.hostalias}/{args.servicedesc} is {args.servicestate} **'
        )
        description = (
            f'***** Nagios *****\n\n'
            f'Notification Type: {args.notificationtype}\n\n'
            f'Service: {args.servicedesc}\n'
            f'Host: {args.hostalias}\n'
            f'Address: {args.hostaddress}\n'
            f'State: {args.servicestate}\n\n'
            f'Date/Time: {args.datetime}\n\n'
            f'Additional Info:\n\n{args.serviceoutput}'
        )
        priority = get_priority(args.notificationtype, args.servicestate)

    send_prowl(apikeys, event, description, priority, url=args.url)


if __name__ == '__main__':
    main()
