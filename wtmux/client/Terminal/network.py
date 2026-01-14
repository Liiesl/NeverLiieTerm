import socket
import ssl
import struct
import json
import sys
import threading
from ...common.config import HOST, PORT, AUTH_TOKEN
from ...common.protocol import CMD_AUTH, CMD_DATA, CMD_RESIZE, CMD_NEW_TAB, CMD_CLOSE_TAB, CMD_SYNC, CMD_LIST_TABS, pack_msg
from .renderer import STDOUT_LOCK 

class NetworkManager:
    def __init__(self, state, renderer):
        self.state = state
        self.renderer = renderer
        self.sock = None
        self.incoming_buffer = b""

    def connect(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock = ctx.wrap_socket(raw, server_hostname=HOST)
        self.sock.settimeout(None)
        self.sock.connect((HOST, PORT))
        self.sock.sendall(pack_msg(CMD_AUTH, 0, AUTH_TOKEN))
        self.sock.sendall(pack_msg(CMD_SYNC, 0, json.dumps([self.state.active_tab])))
        
        self.send_resize()

    def send_resize(self):
        if self.sock and self.renderer:
            h = self.renderer.rows if self.state.in_tui_app else self.renderer.rows - 1
            w = self.renderer.cols
            try:
                self.sock.sendall(pack_msg(CMD_RESIZE, self.state.active_tab, struct.pack('!HH', h, w)))
            except:
                pass

    def send_data(self, data):
        if self.sock:
            try:
                self.sock.sendall(pack_msg(CMD_DATA, self.state.active_tab, data))
            except:
                pass

    def send_new_tab(self):
        if self.sock:
            try:
                self.sock.sendall(pack_msg(CMD_NEW_TAB, 0))
            except:
                pass

    def send_close_tab(self, tab_id):
        if self.sock:
            try:
                self.sock.sendall(pack_msg(CMD_CLOSE_TAB, tab_id))
            except:
                pass

    def send_sync(self, tab_ids):
        if self.sock:
            try:
                self.sock.sendall(pack_msg(CMD_SYNC, 0, json.dumps(tab_ids)))
            except:
                pass

    def process_incoming_data(self, data):
        if self.incoming_buffer:
            data = self.incoming_buffer + data
            self.incoming_buffer = b""

        if data.endswith(b'\x1b'):
            self.incoming_buffer = data[-1:]
            data = data[:-1]
        elif data.endswith(b'\x1b['):
            self.incoming_buffer = data[-2:]
            data = data[:-2]
        elif len(data) >= 3 and data[-3:] == b'\x1b[?':
            self.incoming_buffer = data[-3:]
            data = data[:-3]

        if not data:
            return 

        if b'\x1b[?1049h' in data:
            self.state.in_tui_app = True
            data = data.replace(b'\x1b[?1049h', b'')
            self.renderer.update_layout(force=True, reset_cursor=False, tui_mode=True)
            self.send_resize() 

        elif b'\x1b[?1049l' in data:
            self.state.in_tui_app = False
            
            parts = data.split(b'\x1b[?1049l', 1)
            data = parts[1] if len(parts) > 1 else b""

            data = data.replace(b'\x1b[?1000l', b'')
            data = data.replace(b'\x1b[?1002l', b'') 

            self.renderer.update_layout(force=True, reset_cursor=False, tui_mode=False)
            self.send_resize()
            
            # Use renderer to clear to ensure double-buffer cache is reset
            self.renderer.clear_screen()
            
            self.renderer.render_scrollback(self.state.local_history, self.state.scroll_offset, self.state.partial_line)
            self.renderer.draw_status(self.state.active_tab, False, "Live")

        if not self.state.in_tui_app:
            try:
                text = data.decode('utf-8', errors='ignore')
                if '\x1b' not in text: 
                    parts = text.split('\n')
                    if len(parts) == 1:
                        self.state.partial_line += parts[0]
                    else:
                        if self.state.partial_line:
                            self.state.local_history.append(self.state.partial_line + parts[0])
                            self.state.partial_line = ""
                        else:
                            self.state.local_history.append(parts[0])
                        
                        for l in parts[1:-1]:
                            self.state.local_history.append(l)
                        
                        self.state.partial_line = parts[-1]
            except:
                pass

        if self.state.scroll_offset == 0:
            with STDOUT_LOCK:
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
            
            if not self.state.in_tui_app and b'\x1b[2J' in data:
                 # If server sent clear screen, invalidate our diff cache
                 self.renderer.invalidate_cache()
                 self.renderer.draw_status(self.state.active_tab, self.state.prefix_active, "Live")

    def network_loop(self):
        while self.state.running:
            try:
                header = self.sock.recv(9)
                if not header:
                    break
                cmd, tid, length = struct.unpack('!BII', header)
                
                payload = b""
                while len(payload) < length:
                    chunk = self.sock.recv(length - len(payload))
                    if not chunk:
                        break
                    payload += chunk
                
                if cmd == CMD_DATA and tid == self.state.active_tab:
                    self.process_incoming_data(payload)
                elif cmd == CMD_LIST_TABS:
                    try:
                        self.state.available_tabs = json.loads(payload.decode('utf-8'))
                        self.state.available_tabs.sort()
                    except:
                        pass
            except:
                break
        self.state.running = False