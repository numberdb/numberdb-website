import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class AgentLogRetentionTest(unittest.TestCase):
    def test_old_transcripts_survive_summary_sync_and_dry_run(self):
        for arguments in ([], ['--dry-run']):
            with self.subTest(arguments=arguments), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                scripts = root / 'scripts'
                scripts.mkdir()
                shutil.copyfile(ROOT / 'scripts/agent-log.sh', scripts / 'agent-log.sh')
                runs = root / 'agents/runs'
                runs.mkdir(parents=True)
                transcript = runs / 'old-failed-critique.log'
                transcript.write_text('Irreplaceable session evidence')
                os.utime(transcript, (946684800, 946684800))
                checkout = root / 'summaries'
                (checkout / '.git').mkdir(parents=True)
                commands = root / 'bin'
                commands.mkdir()
                git = commands / 'git'
                git.write_text('#!/bin/sh\nexit 0\n')
                git.chmod(0o700)
                environment = dict(os.environ, NUMBERDB_AGENT_LOG=str(checkout), KEEP_DAYS='0',
                                   PATH=str(commands) + os.pathsep + os.environ['PATH'])
                result = subprocess.run(['/bin/bash', str(scripts / 'agent-log.sh'), *arguments],
                                        env=environment, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(transcript.read_text(), 'Irreplaceable session evidence')
                self.assertIn('preserving all transcripts', result.stdout)
                self.assertFalse(list(checkout.rglob('*.log')))


if __name__ == '__main__':
    unittest.main()
