"""Real OpenAI client and CLI over loopback. No external credentials or requests."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Wire(unittest.TestCase):
    def test_responses(self):
        received = []
        class Server(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                received.append((self.path,payload))
                if len(received)==1:
                    item = dict(type='function_call', name='read_file', id='fc_a', call_id='c1',
                                arguments='{"path":"project.json"}', status='completed')
                else:
                    item = dict(type='message', role='assistant', id='msg_b', status='completed',
                                content=[dict(type='output_text', text='Orchid',annotations=[])])
                data = json.dumps(dict(id='resp_test', object='response', created_at=1,
                    model='wire', status='completed',output=[item])).encode()
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        with tempfile.TemporaryDirectory() as home, HTTPServer(('127.0.0.1',0), Server) as server:
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                env = dict(PATH=os.defpath, HOME=home, OPENAI_API_KEY='wire-test', YOKE_MODEL='wire',
                           OPENAI_BASE_URL=f'http://127.0.0.1:{server.server_port}/v1')
                result = subprocess.run([sys.executable,'-m','yoke','run','--json','--workspace','examples','project?'],
                                        capture_output=True,text=True,timeout=20,env=env)
            finally:
                server.shutdown()
                thread.join()
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertEqual([r[0] for r in received],['/v1/responses']*2)
            history = received[-1][1]['input']
            self.assertEqual(history[-2]['call_id'],history[-1]['call_id'])
            self.assertEqual(json.loads(json.loads(history[-1]['output'])['text']), {'project':'Orchid'})
            self.assertEqual(json.loads(result.stdout.splitlines()[-1])['answer'],'Orchid')
            self.assertNotIn('Orchid',(Path(home)/'.local/state/yoke/events.jsonl').read_text())
