from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'static/js/entry-permalinks.js'
PAGE = '''<!doctype html><title>Entry links</title>
<main data-entry-table="/T1">
  <div class="table-block" id="0"><div class="entry-link-cell">
    <a class="entry-permalink" title="Link to these polynomials" href="/T1?entry=n=0">Link</a></div></div>
  <div class="table-block" data-entry-continuation="0"></div>
</main>
<div id="entry-link-status" role="status"></div>
<script src="/navigation.js"></script>
<script>
(async () => {
  const link = document.querySelector('a');
  const status = document.getElementById('entry-link-status');
  if (status.textContent) throw Error('unsolicited notification');
  const selected = () => document.querySelectorAll('.table-block-focused').length;
  const traverse = direction => new Promise(resolve => {
    window.addEventListener('popstate', resolve, {once:true});
    history[direction]();
  });
  const size = history.length;
  link.click();
  if (status.textContent !== 'The link to these polynomials is now in the address bar.') throw Error('missing notification');
  await new Promise(resolve => setTimeout(resolve, 2150));
  if (status.textContent) throw Error('notification did not expire');
  link.click();
  if (status.textContent) throw Error('notification without a URL change');
  if (location.pathname !== '/T1' || location.search !== '?entry=n=0' ||
      selected() !== 2 || history.length !== size + 1) throw Error('click');
  await traverse('back');
  if (selected() !== 0 || location.pathname !== '/example') throw Error('back');
  await traverse('forward');
  if (selected() !== 2 || status.textContent) throw Error('forward');
  await fetch('/passed');
})().catch(error => fetch('/failed?' + encodeURIComponent(error.message)));
</script>'''.encode()


class EntryPermalinkNavigationTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('chromium'), 'requires Chromium')
    def test_shared_entry_navigation_stays_in_document(self):
        done = threading.Event()
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                content_type = 'text/html'
                if self.path == '/example':
                    body = PAGE
                elif self.path == '/navigation.js':
                    content_type, body = 'text/javascript', SCRIPT.read_bytes()
                else:
                    body = b''
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.end_headers()
                self.wfile.write(body)
                if self.path.startswith(('/passed', '/failed', '/T1')):
                    done.set()

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as profile:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = 'http://127.0.0.1:%s/example' % server.server_port
            with subprocess.Popen(['chromium', '--headless', '--disable-background-networking',
                                   '--disable-gpu', '--user-data-dir=' + profile, url],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as browser:
                try:
                    self.assertTrue(done.wait(15), requests)
                    self.assertIn('/passed', requests)
                    self.assertEqual(requests.count('/example'), 1)
                    self.assertFalse(any(path.startswith('/T1') for path in requests), requests)
                finally:
                    browser.terminate()
                    server.shutdown()
                    thread.join()
