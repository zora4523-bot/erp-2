"""Initialization must release only the test containers it created, even on interruption."""
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import lab


class DatabaseRecovery(unittest.TestCase):
    def setUp(self):
        self.output = self.install('subprocess.check_output',side_effect=[
            'owned-first','127.0.0.1:30301','postgres 18','owned-second','127.0.0.1:30302','postgres 18'])
        self.stop = self.install('subprocess.run')
        self.prepare = self.install('prepare')

    def install(self, name, **kwargs):
        mock = patch('lab.'+name,**kwargs)
        self.addCleanup(mock.stop)
        return mock.start()

    def initialize(self):
        return lab.initialize(Path('.'),'postgres:18',{})

    def removed(self):
        for args,kwargs in self.stop.call_args_list:
            self.assertEqual(args[0][:-1],['docker','stop','-t','5'])
            self.assertTrue(kwargs['check'])
        return [args[0][-1] for args,_ in self.stop.call_args_list]

    def test_one_retry(self):
        self.prepare.side_effect = [TimeoutError(),{'ok':'1'}]
        self.assertEqual(self.initialize(),('owned-second',{'ok':'1'}))
        self.assertEqual(self.removed(),['owned-first'])
        self.assertEqual([call.args[1] for call in self.prepare.await_args_list],[30301,30302])
        self.assertIn('127.0.0.1::5432',self.output.call_args_list[0].args[0])

    def test_stop_after_second_timeout(self):
        self.prepare.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.initialize()
        self.assertEqual(self.removed(),['owned-first','owned-second'])

    def test_interrupt(self):
        self.prepare.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.initialize()
        self.assertEqual(self.removed(),['owned-first'])

    def test_no_retry_when_cleanup_fails(self):
        self.prepare.side_effect = TimeoutError()
        self.stop.side_effect = subprocess.CalledProcessError(1,'docker')
        with self.assertRaises(subprocess.CalledProcessError):
            self.initialize()
        self.assertEqual(self.prepare.await_count,1)
        self.assertEqual(self.removed(),['owned-first'])


if __name__=='__main__':
    unittest.main()
