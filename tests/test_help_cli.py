"""Help must work offline and obey command/argument boundaries."""

import io
import unittest
from unittest.mock import MagicMock, patch

from rich.console import Console

from jdsh import cli


class CommandHelpTests(unittest.TestCase):
    def test_every_command_has_offline_specific_help(self):
        commands = ('status', 'list', 'ls', 'show', 'why', 'check', 'grabber',
                    'confirm', 'start', 'stop', 'pause', 'clear', 'accounts', 'extensions', 'version', 'doctor', 'help',
                    'add', 'remove', 'rm', 'replace', 'enable', 'disable', 'resume', 'force', 'reset', 'priority', 'rename', 'directory', 'move-completed')
        for command in commands:
            for flag in ('-h', '--help'):
                with self.subTest(command=command, flag=flag), \
                     patch.object(cli.config, 'load_settings') as settings, \
                     patch.object(cli, 'JDClient') as client, \
                     patch('sys.stdout', new_callable=io.StringIO) as output:
                    with self.assertRaises(SystemExit) as caught:
                        cli.main([command, flag])
                    self.assertEqual(caught.exception.code, 0)
                    canonical = {'ls': 'list', 'rm': 'remove'}.get(command, command)
                    self.assertIn('usage: jd ' + canonical, output.getvalue())
                    settings.assert_not_called()
                    client.assert_not_called()

    def test_add_help_explains_sources_and_next_steps(self):
        with patch('sys.stdout', new_callable=io.StringIO) as output:
            with self.assertRaises(SystemExit):
                cli.main(['add', '--help'])
        text = output.getvalue()
        for expected in ('--clipboard', '--file', 'URL', 'jd confirm', 'jd start'):
            self.assertIn(expected, text)

    def test_unknown_command_with_help_still_fails(self):
        with patch('sys.stderr', new_callable=io.StringIO), \
             patch.object(cli, 'JDClient') as client:
            with self.assertRaises(SystemExit) as caught:
                cli.main(['unknown', '--help'])
            self.assertEqual(caught.exception.code, 2)
            client.assert_not_called()

    def test_literal_help_after_terminator_is_treated_as_url_and_validated(self):
        client = MagicMock()
        stderr = io.StringIO()
        with patch.object(cli.config, 'load_settings'), \
             patch.object(cli, 'JDClient', return_value=client), \
             patch('sys.stderr', stderr):
            with self.assertRaises(SystemExit) as caught:
                cli.main(['add', '--', '--help'], console=Console(file=io.StringIO()))
        self.assertEqual(caught.exception.code, 1)
        self.assertIn('Unsupported URL scheme', stderr.getvalue())
        client.connect.return_value.linkgrabber.add_links.assert_not_called()

    def test_confirm_reports_move_and_does_not_start_controller(self):
        device = MagicMock()
        device.linkgrabber.query_packages.return_value = [{'uuid': 123}]
        output = io.StringIO()
        cli.cmd_confirm(device, cli._parse_args(['confirm', '--all']), console=Console(file=output, width=120))
        self.assertIn('Submitted confirm request for 1 package ID.', output.getvalue())
        self.assertIn("jd start", output.getvalue())
        device.downloadcontroller.start_downloads.assert_not_called()

    def test_cmd_confirm_guard_rejects_missing_or_conflicting_scope(self):
        import argparse
        from jdsh.errors import JDShError

        for bad_args in (
            None,
            argparse.Namespace(uuids=[], package=None),
            argparse.Namespace(uuids=[], package=None, all_links=False),
            argparse.Namespace(uuids=[1], package=None, all_links=True),
        ):
            with self.subTest(args=bad_args):
                device = MagicMock()
                with self.assertRaises(JDShError):
                    cli.cmd_confirm(device, bad_args, console=Console(file=io.StringIO()))
                device.linkgrabber.query_packages.assert_not_called()
                device.linkgrabber.move_to_downloadlist.assert_not_called()

    def test_top_level_help_documents_explicit_confirm_all_requirement(self):
        output = io.StringIO()
        cli.print_help(console=Console(file=output, width=160))
        normalized = ' '.join(output.getvalue().split())
        self.assertIn('or --all pending packages', normalized)
        self.assertNotIn('no IDs means all pending packages', normalized)
