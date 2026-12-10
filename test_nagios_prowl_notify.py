#!/usr/bin/env python3
"""
Unit tests for nagios_prowl_notify.py
"""

import unittest
from unittest.mock import patch, MagicMock, call
import http.client
import io
import json
import sys
import urllib.error
from io import StringIO

import nagios_prowl_notify


def mock_response(body, status=200):
    """Build a mock urlopen response with a readable body."""
    response = MagicMock()
    response.status = status
    response.read.return_value = body
    response.__enter__.return_value = response
    return response


SUCCESS_BODY = b'{"notifications":[{"apikey":"key1","status":"sent"}]}'


def http_error(code, body=b''):
    """Build an HTTPError with a readable body."""
    return urllib.error.HTTPError(
        'https://api.prowl.app/2/add', code, 'Error', {}, io.BytesIO(body)
    )


class BrokenBody:
    """A response body whose read() raises a truncated-response error."""

    def read(self):
        raise http.client.IncompleteRead(b'', 1)

    def close(self):
        pass


class TestGetPriority(unittest.TestCase):
    """Test the get_priority function."""

    def test_priority_from_state_critical(self):
        """Priority should be determined by CRITICAL state."""
        priority = nagios_prowl_notify.get_priority('RECOVERY', 'CRITICAL')
        self.assertEqual(priority, 'high')

    def test_priority_from_state_down(self):
        """Priority should be determined by DOWN state."""
        priority = nagios_prowl_notify.get_priority('RECOVERY', 'DOWN')
        self.assertEqual(priority, 'high')

    def test_priority_from_state_warning(self):
        """Priority should be determined by WARNING state."""
        priority = nagios_prowl_notify.get_priority('PROBLEM', 'WARNING')
        self.assertEqual(priority, 'normal')

    def test_priority_from_state_ok(self):
        """Priority should be determined by OK state."""
        priority = nagios_prowl_notify.get_priority('PROBLEM', 'OK')
        self.assertEqual(priority, 'moderate')

    def test_priority_from_state_up(self):
        """Priority should be determined by UP state."""
        priority = nagios_prowl_notify.get_priority('PROBLEM', 'UP')
        self.assertEqual(priority, 'moderate')

    def test_priority_from_state_unknown(self):
        """Priority should be determined by UNKNOWN state."""
        priority = nagios_prowl_notify.get_priority('PROBLEM', 'UNKNOWN')
        self.assertEqual(priority, 'normal')

    def test_priority_from_notification_type_problem(self):
        """When state is unknown, use notification type for priority."""
        priority = nagios_prowl_notify.get_priority('PROBLEM', 'SOMEUNKNOWNSTATE')
        self.assertEqual(priority, 'high')

    def test_priority_from_notification_type_recovery(self):
        """Recovery notifications should have low priority."""
        priority = nagios_prowl_notify.get_priority('RECOVERY', 'UNKNOWNSTATE')
        self.assertEqual(priority, 'moderate')

    def test_priority_from_notification_type_acknowledgement(self):
        """Acknowledgement notifications should have normal priority."""
        priority = nagios_prowl_notify.get_priority('ACKNOWLEDGEMENT', 'UNKNOWNSTATE')
        self.assertEqual(priority, 'normal')

    def test_priority_default_fallback(self):
        """Unknown notification type should default to normal."""
        priority = nagios_prowl_notify.get_priority('UNKNOWNTYPE', 'UNKNOWNSTATE')
        self.assertEqual(priority, 'normal')

    def test_priority_case_insensitive(self):
        """get_priority should handle lowercase input."""
        priority = nagios_prowl_notify.get_priority('problem', 'critical')
        self.assertEqual(priority, 'high')


class TestSplitApiKeys(unittest.TestCase):
    """Test the split_api_keys function."""

    def test_single_key(self):
        self.assertEqual(nagios_prowl_notify.split_api_keys('abc'), ['abc'])

    def test_comma_separated_with_whitespace(self):
        self.assertEqual(
            nagios_prowl_notify.split_api_keys(' abc , def ,'),
            ['abc', 'def'],
        )

    def test_empty_and_blank(self):
        self.assertEqual(nagios_prowl_notify.split_api_keys(' , '), [])


class TestSendProwl(unittest.TestCase):
    """Test the send_prowl function."""

    @patch('urllib.request.urlopen')
    def test_send_prowl_success(self, mock_urlopen):
        """A successful API call should not raise."""
        mock_urlopen.return_value = mock_response(SUCCESS_BODY)

        nagios_prowl_notify.send_prowl(
            ['key1'], 'Test Event', 'Test Description', 'high'
        )

        self.assertTrue(mock_urlopen.called)

    @patch('urllib.request.urlopen')
    def test_send_prowl_request_parameters(self, mock_urlopen):
        """Verify the v2 URL, headers, and JSON body."""
        mock_urlopen.return_value = mock_response(SUCCESS_BODY)

        nagios_prowl_notify.send_prowl(
            ['key1', 'key2'], 'Event', 'Desc', 'high',
            url='https://example.com/status',
        )

        request = mock_urlopen.call_args[0][0]
        self.assertEqual(request.full_url, 'https://api.prowl.app/2/add')
        self.assertEqual(request.get_header('Content-type'), 'application/json')
        self.assertRegex(
            request.get_header('Idempotency-key'), r'^[0-9a-f-]{36}$'
        )

        payload = json.loads(request.data.decode('utf-8'))
        self.assertEqual(payload['apikeys'], ['key1', 'key2'])
        self.assertEqual(payload['application'], 'Nagios')
        self.assertEqual(payload['event'], 'Event')
        self.assertEqual(payload['description'], 'Desc')
        self.assertEqual(payload['priority'], 'high')
        self.assertEqual(payload['url'], 'https://example.com/status')

    @patch('urllib.request.urlopen')
    def test_url_omitted_when_not_provided(self, mock_urlopen):
        """The url field should be absent when --url is not used."""
        mock_urlopen.return_value = mock_response(SUCCESS_BODY)

        nagios_prowl_notify.send_prowl(
            ['key1'], 'Event', 'Desc', 'normal'
        )

        request = mock_urlopen.call_args[0][0]
        payload = json.loads(request.data.decode('utf-8'))
        self.assertNotIn('url', payload)

    @patch('urllib.request.urlopen')
    def test_send_prowl_invalid_key_status(self, mock_urlopen):
        """A per-key invalid_api_key result should exit 1."""
        body = (
            b'{"notifications":'
            b'[{"apikey":"key1","status":"error","error":"invalid_api_key"}]}'
        )
        mock_urlopen.return_value = mock_response(body)

        with patch('sys.stderr', new_callable=StringIO) as mock_stderr:
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.send_prowl(
                    ['key1'], 'Event', 'Desc'
                )

        self.assertEqual(cm.exception.code, 1)
        self.assertIn('invalid_api_key', mock_stderr.getvalue())
        self.assertEqual(mock_urlopen.call_count, 1)

    @patch('urllib.request.urlopen')
    def test_send_prowl_mixed_key_results(self, mock_urlopen):
        """A partial failure should name the failing key and exit 1."""
        body = (
            b'{"notifications":['
            b'{"apikey":"good","status":"sent"},'
            b'{"apikey":"bad","status":"error","error":"invalid_api_key"}]}'
        )
        mock_urlopen.return_value = mock_response(body)

        with patch('sys.stderr', new_callable=StringIO) as mock_stderr:
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.send_prowl(
                    ['good', 'bad'], 'Event', 'Desc'
                )

        self.assertEqual(cm.exception.code, 1)
        self.assertIn('bad', mock_stderr.getvalue())
        self.assertIn('invalid_api_key', mock_stderr.getvalue())
        self.assertEqual(mock_urlopen.call_count, 1)

    @patch('urllib.request.urlopen')
    def test_send_prowl_http_error_reports_detail(self, mock_urlopen):
        """Prowl's JSON Problem title and detail should reach stderr."""
        body = (
            b'{"code":"invalid_api_key","title":"Invalid apikey.",'
            b'"detail":"None of the supplied apikeys matched an active account."}'
        )
        mock_urlopen.side_effect = urllib.error.HTTPError(
            'https://api.prowl.app/2/add', 401, 'Unauthorized', {},
            io.BytesIO(body),
        )

        with patch('sys.stderr', new_callable=StringIO) as mock_stderr:
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.send_prowl(
                    ['key1'], 'Event', 'Desc'
                )

        self.assertEqual(cm.exception.code, 1)
        output = mock_stderr.getvalue()
        self.assertIn('Invalid apikey.', output)
        self.assertIn('matched an active account', output)

    @patch('urllib.request.urlopen')
    def test_send_prowl_non_json_error_body(self, mock_urlopen):
        """A non-JSON error body should fall back to the HTTP status."""
        mock_urlopen.side_effect = urllib.error.HTTPError(
            'https://api.prowl.app/2/add', 401, 'Unauthorized', {},
            io.BytesIO(b'<html>proxy error</html>'),
        )

        with patch('sys.stderr', new_callable=StringIO) as mock_stderr:
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.send_prowl(
                    ['key1'], 'Event', 'Desc'
                )

        self.assertEqual(cm.exception.code, 1)
        self.assertIn('HTTP 401', mock_stderr.getvalue())

    @patch('urllib.request.urlopen')
    def test_send_prowl_malformed_success_body(self, mock_urlopen):
        """Malformed JSON in a 200 response should exit 1."""
        mock_urlopen.return_value = mock_response(b'not json')

        with patch('sys.stderr', new_callable=StringIO) as mock_stderr:
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.send_prowl(
                    ['key1'], 'Event', 'Desc'
                )

        self.assertEqual(cm.exception.code, 1)
        self.assertIn('invalid response', mock_stderr.getvalue())

    @patch('urllib.request.urlopen')
    def test_send_prowl_non_200_status(self, mock_urlopen):
        """A non-200 response status should exit 1."""
        mock_urlopen.return_value = mock_response(b'', status=400)

        with patch('sys.stderr', new_callable=StringIO) as mock_stderr:
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.send_prowl(
                    ['key1'], 'Event', 'Desc'
                )

        self.assertEqual(cm.exception.code, 1)
        self.assertIn('HTTP 400', mock_stderr.getvalue())

    @patch('nagios_prowl_notify.time.sleep')
    @patch('urllib.request.urlopen')
    def test_retries_on_truncated_success_body(self, mock_urlopen, mock_sleep):
        """A truncated 200 body should be retried, not raise a traceback."""
        truncated = mock_response(SUCCESS_BODY)
        truncated.read.side_effect = http.client.IncompleteRead(b'part', 10)
        mock_urlopen.side_effect = [
            truncated, mock_response(SUCCESS_BODY)
        ]

        nagios_prowl_notify.send_prowl(['key1'], 'Event', 'Desc')

        self.assertEqual(mock_urlopen.call_count, 2)
        mock_sleep.assert_called_once_with(1)

    @patch('nagios_prowl_notify.time.sleep')
    @patch('urllib.request.urlopen')
    def test_http_error_with_unreadable_body_falls_back_to_status(
            self, mock_urlopen, mock_sleep):
        """An unreadable error body should fall back to the HTTP status."""
        mock_urlopen.side_effect = [
            urllib.error.HTTPError(
                'https://api.prowl.app/2/add', 401, 'Unauthorized', {},
                BrokenBody(),
            )
        ]

        with patch('sys.stderr', new_callable=StringIO) as mock_stderr:
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.send_prowl(['key1'], 'Event', 'Desc')

        self.assertEqual(cm.exception.code, 1)
        self.assertIn('HTTP 401', mock_stderr.getvalue())
        self.assertEqual(mock_urlopen.call_count, 1)
        mock_sleep.assert_not_called()

    @patch('nagios_prowl_notify.time.sleep')
    @patch('urllib.request.urlopen')
    def test_retries_on_500_then_succeeds(self, mock_urlopen, mock_sleep):
        """A 5xx response should be retried once, then succeed."""
        mock_urlopen.side_effect = [
            http_error(500), mock_response(SUCCESS_BODY)
        ]

        nagios_prowl_notify.send_prowl(['key1'], 'Event', 'Desc')

        self.assertEqual(mock_urlopen.call_count, 2)
        mock_sleep.assert_called_once_with(1)

    @patch('nagios_prowl_notify.time.sleep')
    @patch('urllib.request.urlopen')
    def test_retries_on_429_then_succeeds(self, mock_urlopen, mock_sleep):
        """A 429 response should be retried once, then succeed."""
        mock_urlopen.side_effect = [
            http_error(429), mock_response(SUCCESS_BODY)
        ]

        nagios_prowl_notify.send_prowl(['key1'], 'Event', 'Desc')

        self.assertEqual(mock_urlopen.call_count, 2)
        mock_sleep.assert_called_once_with(1)

    @patch('nagios_prowl_notify.time.sleep')
    @patch('urllib.request.urlopen')
    def test_retries_on_connection_error_then_succeeds(
            self, mock_urlopen, mock_sleep):
        """A connection error should be retried once, then succeed."""
        mock_urlopen.side_effect = [
            urllib.error.URLError('refused'), mock_response(SUCCESS_BODY)
        ]

        nagios_prowl_notify.send_prowl(['key1'], 'Event', 'Desc')

        self.assertEqual(mock_urlopen.call_count, 2)
        mock_sleep.assert_called_once_with(1)

    @patch('nagios_prowl_notify.time.sleep')
    @patch('urllib.request.urlopen')
    def test_does_not_retry_on_401(self, mock_urlopen, mock_sleep):
        """A 401 is definitive and should not be retried."""
        mock_urlopen.side_effect = [
            http_error(401, b'{"detail":"bad key"}')
        ]

        with patch('sys.stderr', new_callable=StringIO):
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.send_prowl(['key1'], 'Event', 'Desc')

        self.assertEqual(cm.exception.code, 1)
        self.assertEqual(mock_urlopen.call_count, 1)
        mock_sleep.assert_not_called()

    @patch('nagios_prowl_notify.time.sleep')
    @patch('urllib.request.urlopen')
    def test_gives_up_after_three_attempts(self, mock_urlopen, mock_sleep):
        """Persistent 5xx responses should stop after three attempts."""
        mock_urlopen.side_effect = [
            http_error(503), http_error(503), http_error(503)
        ]

        with patch('sys.stderr', new_callable=StringIO):
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.send_prowl(['key1'], 'Event', 'Desc')

        self.assertEqual(cm.exception.code, 1)
        self.assertEqual(mock_urlopen.call_count, 3)
        self.assertEqual(mock_sleep.call_args_list, [call(1), call(2)])

    @patch('nagios_prowl_notify.time.monotonic')
    @patch('nagios_prowl_notify.time.sleep')
    @patch('urllib.request.urlopen')
    def test_overall_deadline_stops_retries(
            self, mock_urlopen, mock_sleep, mock_monotonic):
        """A hung request must not exceed the total send budget."""
        mock_monotonic.side_effect = [100.0, 100.0, 111.0]
        mock_urlopen.side_effect = [http_error(500)]

        with patch('sys.stderr', new_callable=StringIO):
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.send_prowl(['key1'], 'Event', 'Desc')

        self.assertEqual(cm.exception.code, 1)
        self.assertEqual(mock_urlopen.call_count, 1)
        mock_sleep.assert_not_called()
        self.assertEqual(mock_urlopen.call_args[1]['timeout'], 5.0)

    @patch('nagios_prowl_notify.time.sleep')
    @patch('urllib.request.urlopen')
    def test_retries_server_error_status_then_succeeds(
            self, mock_urlopen, mock_sleep):
        """A per-key server_error should be retried, then succeed."""
        server_error_body = (
            b'{"notifications":[{"apikey":"key1",'
            b'"status":"error","error":"server_error"}]}'
        )
        mock_urlopen.side_effect = [
            mock_response(server_error_body), mock_response(SUCCESS_BODY)
        ]

        nagios_prowl_notify.send_prowl(['key1'], 'Event', 'Desc')

        self.assertEqual(mock_urlopen.call_count, 2)
        mock_sleep.assert_called_once_with(1)

    @patch('nagios_prowl_notify.time.sleep')
    @patch('urllib.request.urlopen')
    def test_idempotency_key_is_reused_across_retries(
            self, mock_urlopen, mock_sleep):
        """Every retry must carry the same Idempotency-Key."""
        server_error_body = (
            b'{"notifications":[{"apikey":"key1",'
            b'"status":"error","error":"server_error"}]}'
        )
        mock_urlopen.side_effect = [
            mock_response(server_error_body), mock_response(SUCCESS_BODY)
        ]

        nagios_prowl_notify.send_prowl(['key1'], 'Event', 'Desc')

        requests = [args[0][0] for args in mock_urlopen.call_args_list]
        keys = [request.get_header('Idempotency-key') for request in requests]
        self.assertEqual(len(set(keys)), 1)
        self.assertTrue(keys[0])


class TestMain(unittest.TestCase):
    """Test the main function."""

    @patch('nagios_prowl_notify.send_prowl')
    @patch('sys.argv', ['nagios_prowl_notify.py', 'host',
                        '--apikey', 'test_key',
                        '--notificationtype', 'PROBLEM',
                        '--hostname', 'server01',
                        '--hoststate', 'DOWN',
                        '--hostaddress', '192.168.1.10',
                        '--hostoutput', 'PING CRITICAL - Host unreachable',
                        '--datetime', 'Mon Jun 9 12:34:56 PDT 2026'])
    def test_main_host_notification(self, mock_send_prowl):
        """Test main function with host notification."""
        nagios_prowl_notify.main()

        # Verify send_prowl was called
        self.assertTrue(mock_send_prowl.called)

        # Get the call arguments
        args, kwargs = mock_send_prowl.call_args
        apikeys, event, description, priority = args

        self.assertEqual(apikeys, ['test_key'])

        # Verify event message
        self.assertIn('PROBLEM Host Alert', event)
        self.assertIn('server01', event)
        self.assertIn('DOWN', event)

        # Verify description
        self.assertIn('Notification Type: PROBLEM', description)
        self.assertIn('Host: server01', description)
        self.assertIn('State: DOWN', description)
        self.assertIn('Address: 192.168.1.10', description)
        self.assertIn('PING CRITICAL', description)

        # Verify priority (DOWN state = high)
        self.assertEqual(priority, 'high')
        self.assertIsNone(kwargs['url'])

    @patch('nagios_prowl_notify.send_prowl')
    @patch('sys.argv', ['nagios_prowl_notify.py', 'service',
                        '--apikey', 'test_key',
                        '--notificationtype', 'RECOVERY',
                        '--servicedesc', 'HTTP',
                        '--hostalias', 'webserver',
                        '--hostaddress', '10.0.0.5',
                        '--servicestate', 'OK',
                        '--serviceoutput', 'HTTP OK: HTTP/1.1 200 OK',
                        '--datetime', 'Mon Jun 9 13:45:00 PDT 2026'])
    def test_main_service_notification(self, mock_send_prowl):
        """Test main function with service notification."""
        nagios_prowl_notify.main()

        # Verify send_prowl was called
        self.assertTrue(mock_send_prowl.called)

        # Get the call arguments
        args, kwargs = mock_send_prowl.call_args
        apikeys, event, description, priority = args

        self.assertEqual(apikeys, ['test_key'])

        # Verify event message
        self.assertIn('RECOVERY Service Alert', event)
        self.assertIn('webserver/HTTP', event)
        self.assertIn('OK', event)

        # Verify description
        self.assertIn('Notification Type: RECOVERY', description)
        self.assertIn('Service: HTTP', description)
        self.assertIn('Host: webserver', description)
        self.assertIn('Address: 10.0.0.5', description)
        self.assertIn('State: OK', description)
        self.assertIn('HTTP OK: HTTP/1.1 200 OK', description)

        # Verify priority (OK state = moderate)
        self.assertEqual(priority, 'moderate')
        self.assertIsNone(kwargs['url'])

    @patch('nagios_prowl_notify.send_prowl')
    @patch('sys.argv', ['nagios_prowl_notify.py', 'service',
                        '--apikey', 'test_key',
                        '--notificationtype', 'PROBLEM',
                        '--servicedesc', 'MySQL',
                        '--hostalias', 'db-server',
                        '--hostaddress', '10.0.0.20',
                        '--servicestate', 'CRITICAL',
                        '--serviceoutput', 'Connection refused',
                        '--datetime', 'Mon Jun 9 14:00:00 PDT 2026'])
    def test_main_critical_service(self, mock_send_prowl):
        """Test critical service notification has high priority."""
        nagios_prowl_notify.main()

        priority = mock_send_prowl.call_args[0][3]
        self.assertEqual(priority, 'high')

    @patch('nagios_prowl_notify.send_prowl')
    @patch('sys.argv', ['nagios_prowl_notify.py', 'host',
                        '--apikey', 'key1,key2',
                        '--notificationtype', 'PROBLEM',
                        '--hostname', 'server01',
                        '--hoststate', 'DOWN',
                        '--hostaddress', '192.168.1.10',
                        '--hostoutput', 'down',
                        '--datetime', 'now'])
    def test_main_splits_multiple_keys(self, mock_send_prowl):
        """Comma-separated pager keys should arrive as a list."""
        nagios_prowl_notify.main()

        apikeys = mock_send_prowl.call_args[0][0]
        self.assertEqual(apikeys, ['key1', 'key2'])

    @patch('nagios_prowl_notify.send_prowl')
    @patch('sys.argv', ['nagios_prowl_notify.py', 'host',
                        '--apikey', 'test_key',
                        '--notificationtype', 'PROBLEM',
                        '--hostname', 'server01',
                        '--hoststate', 'DOWN',
                        '--hostaddress', '192.168.1.10',
                        '--hostoutput', 'down',
                        '--datetime', 'now',
                        '--url', 'https://example.com'])
    def test_main_passes_url(self, mock_send_prowl):
        """The optional --url should be forwarded to send_prowl."""
        nagios_prowl_notify.main()

        self.assertEqual(
            mock_send_prowl.call_args[1]['url'], 'https://example.com'
        )

    @patch('nagios_prowl_notify.send_prowl')
    @patch('sys.argv', ['nagios_prowl_notify.py', 'host',
                        '--apikey', ' , ',
                        '--notificationtype', 'PROBLEM',
                        '--hostname', 'server01',
                        '--hoststate', 'DOWN',
                        '--hostaddress', '192.168.1.10',
                        '--hostoutput', 'down',
                        '--datetime', 'now'])
    def test_main_empty_apikey(self, mock_send_prowl):
        """A blank --apikey should be a usage error before any send."""
        with patch('sys.stderr', new_callable=StringIO):
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.main()

        self.assertEqual(cm.exception.code, 2)
        mock_send_prowl.assert_not_called()

    @patch('sys.argv', ['nagios_prowl_notify.py'])
    def test_main_no_subcommand(self):
        """Test main exits when no subcommand is provided."""
        with patch('sys.stderr', new_callable=StringIO):
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.main()

            # Should exit with code 2
            self.assertEqual(cm.exception.code, 2)

    @patch('sys.argv', ['nagios_prowl_notify.py', 'host', '--apikey', 'test'])
    def test_main_missing_required_args(self):
        """Test main exits when required arguments are missing."""
        with patch('sys.stderr', new_callable=StringIO):
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.main()

            # ArgumentParser exits with code 2 for invalid arguments
            self.assertEqual(cm.exception.code, 2)


class TestVersion(unittest.TestCase):
    """Test the version constant and --version flag."""

    def test_module_version(self):
        self.assertEqual(nagios_prowl_notify.__version__, '1.1.0')

    @patch('sys.argv', ['nagios_prowl_notify.py', '--version'])
    def test_version_flag_prints_version(self):
        with patch('sys.stdout', new_callable=StringIO) as mock_stdout:
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.main()

        self.assertEqual(cm.exception.code, 0)
        self.assertIn('1.1.0', mock_stdout.getvalue())


class TestHelpOutput(unittest.TestCase):
    """Test the top-level help output."""

    @patch('sys.argv', ['nagios_prowl_notify.py', '--help'])
    def test_help_mentions_subcommand_help(self):
        """The positional section should direct users to -h for detail."""
        with patch('sys.stdout', new_callable=StringIO) as mock_stdout:
            with self.assertRaises(SystemExit) as cm:
                nagios_prowl_notify.main()

        self.assertEqual(cm.exception.code, 0)
        output = mock_stdout.getvalue()
        self.assertIn(
            'positional arguments (use with -h for more detail)', output
        )
        self.assertNotIn('detailed information', output)


class TestBuildCommonArgs(unittest.TestCase):
    """Test the build_common_args function."""

    def test_build_common_args_returns_parser(self):
        """build_common_args should return an ArgumentParser."""
        parser = nagios_prowl_notify.build_common_args()
        self.assertIsNotNone(parser)
        # ArgumentParser instance check
        self.assertTrue(hasattr(parser, 'add_argument'))


if __name__ == '__main__':
    unittest.main()
