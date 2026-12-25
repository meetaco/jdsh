import contextlib
import io
import unittest
from types import SimpleNamespace
from unittest.mock import call, MagicMock, patch

from jdsh import cli, config, services, tui
from jdsh.client import JDClient
from jdsh.errors import ConfigError, JDConnectionError, ServiceError, StatsError


class ClientErrorTests(unittest.TestCase):
    def test_connection_uses_injected_settings(self):
        api = MagicMock()
        client = JDClient(config.Settings('jd.local', 1234, allow_insecure_remote=True), api=api)
        self.assertIs(client.connect(), api.get_device.return_value)
        api.direct_connect.assert_called_once_with('jd.local', 1234, timeout=3.0)

    def test_connection_failure_raises_without_output_or_exit(self):
        for failure in (False, RuntimeError('network down')):
            with self.subTest(failure=failure):
                api = MagicMock()
                if failure is False:
                    api.direct_connect.return_value = False
                else:
                    api.direct_connect.side_effect = failure
                client = JDClient(api=api)
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    with self.assertRaises(JDConnectionError):
                        client.connect()
                self.assertIsNone(client.device)
                api.get_device.assert_not_called()
                self.assertEqual(stdout.getvalue() + stderr.getvalue(), '')

    def test_stats_failure_keeps_cause(self):
        client = JDClient(api=MagicMock())
        client.device = MagicMock()
        cause = RuntimeError('offline')
        client.device.downloads.query_links.side_effect = cause
        with self.assertRaisesRegex(StatsError, 'offline') as caught:
            client.fetch_stats()
        self.assertIs(caught.exception.__cause__, cause)

    def test_toggle_failure_raises_service_error(self):
        for state, method in [('RUNNING', 'stop_downloads'), ('STOPPED', 'start_downloads')]:
            with self.subTest(state=state):
                client = JDClient(api=MagicMock())
                client.device = MagicMock()
                getattr(client.device.downloadcontroller, method).side_effect = RuntimeError('denied')
                with self.assertRaisesRegex(ServiceError, 'denied'):
                    client.toggle_state(state)

    def test_service_errors_have_common_base(self):
        for error in (services.ShowError, services.CheckError, services.WhyError, services.ReplacementError):
            self.assertTrue(issubclass(error, ServiceError))


class CLIErrorTests(unittest.TestCase):
    def run_failure(self, argv, client, expected):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(cli.config, 'load_settings', return_value=config.Settings()), \
             patch.object(cli, 'JDClient', return_value=client), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as caught:
                cli.main(argv)
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(stdout.getvalue(), '')
        self.assertIn(expected, stderr.getvalue())
        self.assertNotIn('Traceback', stderr.getvalue())

    def test_api_failures_use_stderr_exit_one_without_success_output(self):
        cases = [(['status'], 'downloadcontroller', 'get_current_state'),
                 (['list'], 'downloads', 'query_links'), (['grabber'], 'linkgrabber', 'query_links'),
                 (['start'], 'downloadcontroller', 'start_downloads'),
                 (['clear'], 'downloads', 'cleanup'), (['confirm', '--all'], 'linkgrabber', 'move_to_downloadlist')]
        for argv, namespace, method in cases:
            with self.subTest(argv=argv):
                client = MagicMock()
                client.connect.return_value.linkgrabber.query_packages.return_value = [{'uuid': 123}]
                getattr(getattr(client.connect.return_value, namespace), method).side_effect = RuntimeError('API unavailable')
                self.run_failure(argv, client, 'API unavailable')

    def test_json_failure_does_not_write_stdout(self):
        client = MagicMock()
        client.connect.return_value.downloads.query_links.side_effect = RuntimeError('API unavailable')
        self.run_failure(['show', '123', '--json'], client, 'Failed to query download link')

    def test_connection_failure_is_reported_at_entry(self):
        client = MagicMock()
        client.connect.side_effect = JDConnectionError('Connection Error: refused')
        self.run_failure(['list'], client, 'Connection Error: refused')

    def test_invalid_settings_prevent_connection(self):
        with patch.object(cli.config, 'load_settings', side_effect=ConfigError('PORT invalid')), \
             patch.object(cli, 'JDClient') as client, patch('sys.stderr', new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as caught:
                cli.main(['list'])
        self.assertEqual(caught.exception.code, 1)
        self.assertIn('PORT invalid', stderr.getvalue())
        client.assert_not_called()

    def test_help_does_not_load_settings_or_create_client(self):
        for argv in (['help'], ['--help']):
            with self.subTest(argv=argv), patch.object(cli.config, 'load_settings') as load, \
                 patch.object(cli, 'JDClient') as client, patch.object(cli.rendering, 'print_help') as help:
                cli.main(argv)
                load.assert_not_called()
                client.assert_not_called()
                help.assert_called_once()

    def test_parser_exit_two_is_preserved(self):
        with patch('sys.stderr', new_callable=io.StringIO), patch.object(cli, 'JDClient') as client:
            with self.assertRaises(SystemExit) as caught:
                cli.main(['check'])
        self.assertEqual(caught.exception.code, 2)
        client.assert_not_called()

    def test_ctrl_c_is_not_converted_to_operation_error(self):
        with self.assertRaises(KeyboardInterrupt):
            cli._execute(MagicMock(side_effect=KeyboardInterrupt))


def replacement_device(*availability, collecting=False):
    device = MagicMock()
    device.linkgrabber.add_links.return_value = {'id': 42}
    device.linkgrabber.is_collecting.return_value = collecting
    device.linkgrabber.query_links.return_value = [
        {'uuid': 1000 + index, 'availability': state} for index, state in enumerate(availability)
    ]
    model_queue(device, 123, [1000 + index for index in range(len(availability))])
    return device


def model_queue(device, original_id, queued_ids, **original):
    """Original link in package 5; queued links join it only after moveLinks."""
    moved = []
    package = {'uuid': 5, 'saveTo': '/dl/pkg'}

    def action(path, params=()):
        if path == '/downloadsV2/moveLinks':
            moved.extend(params[0])

    def query_links(params):
        if 'linkUUIDs' in params[0]:
            return [{'uuid': original_id, 'packageUUID': 5, 'priority': 'DEFAULT', **original}]
        return [{'uuid': link_id, 'packageUUID': 5 if link_id in moved else 6}
                for link_id in queued_ids]

    device.action.side_effect = action
    device.downloads.query_links.side_effect = query_links
    device.downloads.query_packages.return_value = [package]


def fake_time():
    now = [0.0]
    return {'clock': lambda: now[0], 'sleep': lambda seconds: now.__setitem__(0, now[0] + seconds)}


class ReplacementTests(unittest.TestCase):
    def assert_original_kept(self, device, message):
        with self.assertRaisesRegex(services.ReplacementError, message):
            services.replace_download(device, '123', 'https://example.org', **fake_time())
        device.downloads.remove_links.assert_not_called()

    def test_removal_failure_reports_added_replacement(self):
        device = replacement_device('ONLINE')
        device.downloads.remove_links.side_effect = RuntimeError('remove denied')
        with self.assertRaisesRegex(services.ReplacementError, 'Replacement was added, but removing original'):
            services.replace_download(device, '123', 'https://example.org', **fake_time())
        device.linkgrabber.add_links.assert_called_once()

    def test_addition_failure_keeps_original(self):
        device = MagicMock()
        device.linkgrabber.add_links.side_effect = RuntimeError('add denied')
        self.assert_original_kept(device, 'original was not removed')

    def test_offline_replacement_keeps_original(self):
        device = replacement_device('ONLINE', 'OFFLINE')
        self.assert_original_kept(device, 'offline')
        device.linkgrabber.move_to_downloadlist.assert_not_called()
        device.downloadcontroller.start_downloads.assert_not_called()

    def test_unconfirmed_replacement_times_out_and_keeps_original(self):
        for device in (
            replacement_device(),
            replacement_device('UNKNOWN'),
            replacement_device('TEMP_UNKNOWN'),
            replacement_device('ONLINE', collecting=True),
        ):
            self.assert_original_kept(device, 'not confirmed online')
            device.linkgrabber.move_to_downloadlist.assert_not_called()

    def test_missing_job_id_keeps_original(self):
        device = replacement_device('ONLINE')
        device.linkgrabber.add_links.return_value = None
        self.assert_original_kept(device, 'no add job ID')
        device.linkgrabber.move_to_downloadlist.assert_not_called()

    def test_refused_move_or_start_keeps_original(self):
        device = replacement_device('ONLINE')
        device.linkgrabber.move_to_downloadlist.return_value = False
        self.assert_original_kept(device, 'replacement confirm')

    def test_refused_start_reports_how_to_start_the_replacement(self):
        device = replacement_device('ONLINE')
        device.downloads.force_download.return_value = False
        with self.assertRaisesRegex(services.ReplacementError, "Run 'jd force 1000'"):
            services.replace_download(device, '123', 'https://example.org', **fake_time())
        device.downloads.remove_links.assert_called_once_with([123], [])

    def test_replacement_joins_original_package_with_its_priority(self):
        device = replacement_device('ONLINE')
        model_queue(device, 123, [1000], priority='HIGH')
        services.replace_download(device, '123', 'https://example.org', **fake_time())
        self.assertEqual([c.args for c in device.action.call_args_list], [
            ('/downloadsV2/moveLinks', [[1000], 123, 5]),
            ('/downloadsV2/setPriority', ['HIGH', [1000], []]),
        ])
        device.downloads.remove_links.assert_called_once_with([123], [])

    def test_unknown_original_adds_nothing(self):
        device = replacement_device('ONLINE')
        device.downloads.query_links.side_effect = None
        device.downloads.query_links.return_value = []
        self.assert_original_kept(device, 'not found')
        device.linkgrabber.add_links.assert_not_called()

    def test_move_into_package_that_does_nothing_keeps_original(self):
        device = replacement_device('ONLINE')
        device.action.side_effect = None
        self.assert_original_kept(device, 'did not appear in the original package')
        device.downloads.force_download.assert_not_called()

    def test_move_that_queues_nothing_keeps_original(self):
        device = replacement_device('ONLINE')
        model_queue(device, 123, [])
        self.assert_original_kept(device, 'did not appear in the download queue')
        device.downloads.force_download.assert_not_called()

    def test_links_found_after_an_early_idle_answer_are_checked(self):
        device = replacement_device()
        first = {'uuid': 7, 'availability': 'ONLINE'}
        device.linkgrabber.is_collecting.side_effect = [False, False, True, False, False]
        device.linkgrabber.query_links.side_effect = [
            [first], [first], [first, {'uuid': 8, 'availability': 'OFFLINE'}],
        ]
        self.assert_original_kept(device, 'offline')
        device.linkgrabber.move_to_downloadlist.assert_not_called()

    def test_poll_errors_and_bad_responses_keep_original(self):
        for response, message in (
            (RuntimeError('connection lost'), 'connection lost'),
            (None, 'invalid LinkGrabber link list'),
            ([{'availability': 'ONLINE'}], 'was not removed'),
        ):
            device = replacement_device()
            device.linkgrabber.query_links.side_effect = [response]
            self.assert_original_kept(device, message)
            device.linkgrabber.move_to_downloadlist.assert_not_called()
        device = replacement_device('ONLINE')
        device.linkgrabber.add_links.return_value = {}
        self.assert_original_kept(device, 'no add job ID')

    def test_success_moves_confirms_starts_then_removes(self):
        device = replacement_device('ONLINE', 'ONLINE')
        services.replace_download(device, '123', 'https://example.org', **fake_time())
        device.linkgrabber.add_links.assert_called_once_with([{
            'links': 'https://example.org', 'autostart': False,
            'packageName': 'Rep_123', 'assignJobID': True,
            'destinationFolder': '/dl/pkg', 'overwritePackagizerRules': True,
        }])
        changes = [c for c in device.mock_calls if c[0] in (
            'linkgrabber.move_to_downloadlist', 'downloads.query_links',
            'action', 'downloads.force_download', 'downloads.remove_links',
        )]
        self.assertEqual(changes, [
            call.downloads.query_links([{'priority': True, 'linkUUIDs': [123]}]),
            call.linkgrabber.move_to_downloadlist([1000, 1001], []),
            call.downloads.query_links([{'uuid': True, 'startAt': 0, 'maxResults': -1}]),
            call.action('/downloadsV2/moveLinks', [[1000, 1001], 123, 5]),
            call.downloads.query_links([{'uuid': True, 'startAt': 0, 'maxResults': -1}]),
            call.action('/downloadsV2/setPriority', ['DEFAULT', [1000, 1001], []]),
            call.downloads.remove_links([123], []),
            call.downloads.force_download([1000, 1001], []),
        ])
        device.downloadcontroller.start_downloads.assert_not_called()


class TUIErrorTests(unittest.TestCase):
    def test_poll_failure_provides_visible_reason_and_can_recover(self):
        client = MagicMock()
        client.fetch_stats.side_effect = [StatsError('offline'), ('STOPPED', [], [])]
        self.assertEqual(tui.tui_runtime.poll_stats(client), ('ERROR', [], [], 'ERROR: offline'))
        self.assertEqual(tui.tui_runtime.poll_stats(client), ('STOPPED', [], [], None))

    def test_toggle_failure_is_rendered_instead_of_discarded(self):
        client = MagicMock()
        client.settings = config.Settings()
        client.fetch_stats.return_value = ('STOPPED', [], [])
        client.toggle_state.side_effect = ServiceError('start denied')
        with patch.object(tui, 'Console'), patch.object(tui, 'Live'), \
             patch.object(tui, 'generate_layout') as render, patch.object(tui, 'KeyboardInput') as keyboard, \
             patch.object(tui.time, 'monotonic', return_value=0.0):
            tui.Console.return_value.size = SimpleNamespace(width=100, height=25)
            keyboard.return_value.__enter__.return_value.get_key.side_effect = ['s', KeyboardInterrupt]
            tui.run(client)
        self.assertTrue(any(c.kwargs.get('override_status') == 'ERROR: start denied' for c in render.call_args_list))
        client.toggle_state.assert_called_once_with('STOPPED')

    def test_failed_poll_does_not_toggle_from_unknown_state(self):
        client = MagicMock()
        client.settings = config.Settings()
        client.fetch_stats.side_effect = StatsError('offline')
        with patch.object(tui, 'Console'), patch.object(tui, 'Live'), \
             patch.object(tui, 'generate_layout'), patch.object(tui, 'KeyboardInput') as keyboard, \
             patch.object(tui.time, 'monotonic', return_value=0.0), patch.object(tui.time, 'sleep'):
            tui.Console.return_value.size = SimpleNamespace(width=100, height=25)
            keyboard.return_value.__enter__.return_value.get_key.side_effect = ['s', KeyboardInterrupt]
            tui.run(client)
        client.toggle_state.assert_not_called()

    def test_error_markup_is_literal_and_long_messages_do_not_expand_rows(self):
        from rich.console import Console
        for message in ('ERROR: [errno 111] [red]refused[/red]', 'ERROR: line\n' + 'x' * 1000):
            with self.subTest(message=message):
                output = io.StringIO()
                console = Console(file=output, width=120, height=20, force_terminal=False)
                console.print(tui.generate_layout('ERROR', [], [], override_status=message))
                self.assertEqual(len(output.getvalue().splitlines()), 20)
                if '[errno' in message:
                    self.assertIn('[errno 111]', output.getvalue())
                else:
                    self.assertIn('…', output.getvalue())


class DebugAndStartupTests(unittest.TestCase):
    def test_debug_traceback_goes_to_stderr_and_logger_state_is_restored(self):
        import logging
        logger = logging.getLogger('jdsh')
        previous = (logger.level, logger.propagate, list(logger.handlers))
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict('os.environ', {'JDSH_DEBUG': '1'}), \
             patch.object(cli, '_main', side_effect=TypeError('programming failure')), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit):
                cli.main(['status'])
        self.assertEqual(stdout.getvalue(), '')
        self.assertIn('Traceback', stderr.getvalue())
        self.assertIn('TypeError: programming failure', stderr.getvalue())
        self.assertEqual((logger.level, logger.propagate, list(logger.handlers)), previous)

    def test_default_errors_remain_without_tracebacks(self):
        with patch.dict('os.environ', {'JDSH_DEBUG': '0'}), \
             patch.object(cli, '_main', side_effect=TypeError('failure')), \
             patch('sys.stderr', new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit):
                cli.main(['status'])
        self.assertEqual(stderr.getvalue(), 'Error: failure\n')

    def test_no_argument_startup_loads_connects_then_runs_tui(self):
        settings = config.Settings('example.org', 1234, 0.25)
        events = MagicMock()
        with patch.object(cli.config, 'load_settings', events.load), \
             patch.object(cli, 'JDClient', events.client), patch.object(cli.tui, 'run', events.tui):
            events.load.return_value = settings
            cli.main([])
        self.assertEqual(events.mock_calls, [
            call.load(None), call.client(settings), call.client().connect(), call.tui(events.client.return_value, console=None),
        ])

    def test_replace_cli_failure_never_prints_success(self):
        client = MagicMock()
        client.connect.return_value.linkgrabber.add_links.side_effect = RuntimeError('add denied')
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(cli.config, 'load_settings', return_value=config.Settings()), \
             patch.object(cli, 'JDClient', return_value=client), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as caught:
                cli.main(['replace', '123', 'https://example.org'])
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(stdout.getvalue(), '')
        self.assertIn('original was not removed', stderr.getvalue())

    def test_clipboard_error_uses_common_application_base(self):
        from jdsh.clipboard import ClipboardError
        from jdsh.errors import JDShError
        self.assertTrue(issubclass(ClipboardError, JDShError))

    def test_dispatch_reports_missing_handler_explicitly(self):
        from types import SimpleNamespace
        with patch.object(cli.arguments, 'parse_args', return_value=SimpleNamespace(command='future')), \
             patch.object(cli.config, 'load_settings', return_value=config.Settings()), \
             patch.object(cli, 'JDClient'), patch('sys.stderr', new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit):
                cli.main(['future'])
        self.assertIn('Unsupported command: future', stderr.getvalue())

    def test_debug_includes_polling_failure(self):
        client = MagicMock()
        client.fetch_stats.side_effect = StatsError('offline')
        with patch.dict('os.environ', {'JDSH_DEBUG': '1'}), patch('sys.stderr', new_callable=io.StringIO) as stderr:
            with cli._debug_logging():
                self.assertEqual(tui.tui_runtime.poll_stats(client)[0], 'ERROR')
        self.assertIn('Polling failed', stderr.getvalue())
        self.assertIn('StatsError: offline', stderr.getvalue())
