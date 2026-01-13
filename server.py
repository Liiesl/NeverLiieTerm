import os
import sys
import socket
import threading
import struct
import json
import ssl
import subprocess
import glob
import re
import time

# Configuration
HOST = '127.0.0.1'
PORT = 65432
AUTH_TOKEN = "MySecretPass123"
STORAGE_DIR = "tab_history"
META_DIR = "tab_meta" # New directory for metadata (CWD)

# Protocol Constants
CMD_AUTH      = 0x00
CMD_DATA      = 0x01
CMD_RESIZE    = 0x02
CMD_NEW_TAB   = 0x03
CMD_CLOSE_TAB = 0x04
CMD_SYNC      = 0x05
CMD_SYNC_ACK  = 0x06
CMD_SYNC_FAIL = 0x07
CMD_LIST_TABS = 0x08  # <--- NEW PROTOCOL ID

# --- GLOBAL REGISTRY ---
GLOBAL_PTYS = {}
GLOBAL_LOCK = threading.Lock()
ACTIVE_CLIENTS = [] # Keep track of clients to broadcast updates
CLIENTS_LOCK = threading.Lock()
NEXT_TAB_ID = 1

def ensure_storage():
    if not os.path.exists(STORAGE_DIR):
        os.makedirs(STORAGE_DIR)
    if not os.path.exists(META_DIR):
        os.makedirs(META_DIR)

class PtyInstance:
    def __init__(self, tab_id, restore_mode=False):
        self.tab_id = tab_id
        self.send_func = None 
        self.history = b""   
        self.running = True
        self.is_windows = os.name == 'nt'
        self.lock = threading.Lock()
        
        # CWD Tracking
        self.cwd = self.load_metadata() 
        self.last_saved_cwd = self.cwd
        
        self.win_prompt_re = re.compile(rb'\[Tab \d+\] (.*?)(?:>|\$)')

        # 1. File Persistence Setup
        self.file_path = os.path.join(STORAGE_DIR, f"tab_{tab_id}.dat")
        
        # 2. Load existing history
        initial_history = b""
        if os.path.exists(self.file_path):
            try:
                with open(self.file_path, 'rb') as f:
                    initial_history = f.read()
            except Exception as e:
                print(f"Error loading history for Tab {tab_id}: {e}")

        try:
            # Prepare starting directory
            start_dir = self.cwd if self.cwd and os.path.isdir(self.cwd) else None

            if self.is_windows:
                from winpty import PtyProcess
                
                # 1. Spawn a CLEAN cmd.exe at the correct directory
                self.proc = PtyProcess.spawn(['cmd.exe'], dimensions=(30, 100), cwd=start_dir)
                os.environ['PROMPT'] = f'[Tab {tab_id}] $P$G'

                # 2. Inject the Restore Command via Stdin (Simulating User Input)
                if restore_mode and initial_history:
                    # Create temp replay file
                    replay_file = os.path.abspath(os.path.join(STORAGE_DIR, f"replay_{tab_id}.tmp"))
                    
                    # Add a visual separator
                    sep = f"\r\n\x1b[1;30m--- RESTORED SESSION ---\x1b[0m\r\n"
                    
                    with open(replay_file, 'wb') as f:
                        f.write(initial_history + sep.encode('utf-8'))
                    
                    # Wait briefly for CMD to initialize
                    time.sleep(0.1)
                    
                    # Prepare the path for Windows (Backslashes)
                    replay_path_win = replay_file.replace('/', '\\')
                    
                    # COMMAND: Clear Screen -> Type History -> Delete Temp File
                    # CRITICAL FIX: This must be a STRING, not bytes. WinPty expects Unicode.
                    injection = f'cls && type "{replay_path_win}" && del "{replay_path_win}"\r\n'
                    
                    # Write as String (Simulate User Typing)
                    self.proc.write(injection)
                    
                    # Clear internal history so we don't duplicate it.
                    # The 'type' command will echo the file content back to read_loop.
                    self.history = b""
                else:
                    self.history = initial_history

            else:
                # LINUX logic (Unchanged)
                import pty
                self.history = initial_history
                self.master_fd, self.slave_fd = pty.openpty()
                self.proc = subprocess.Popen(
                    os.environ.get('SHELL', '/bin/bash'),
                    stdin=self.slave_fd, stdout=self.slave_fd, stderr=self.slave_fd,
                    cwd=start_dir,
                    close_fds=True, preexec_fn=os.setsid
                )
                os.close(self.slave_fd)
                
            threading.Thread(target=self.read_loop, daemon=True).start()
            threading.Thread(target=self.cwd_monitor_loop, daemon=True).start()
            
        except Exception as e:
            print(f"Failed to spawn PTY {tab_id}: {e}")
            self.running = False

    def load_metadata(self):
        meta_path = os.path.join(META_DIR, f"tab_{self.tab_id}.json")
        if os.path.exists(meta_path):
            try:
                with open(meta_path, 'r') as f:
                    return json.load(f).get("cwd")
            except: pass
        return None

    def save_metadata(self):
        if not self.cwd: return
        meta_path = os.path.join(META_DIR, f"tab_{self.tab_id}.json")
        try:
            with open(meta_path, 'w') as f:
                json.dump({"cwd": self.cwd}, f)
        except: pass

    def cwd_monitor_loop(self):
        while self.running:
            try:
                if not self.is_windows:
                    try:
                        link = f"/proc/{self.proc.pid}/cwd"
                        if os.path.exists(link):
                            current = os.readlink(link)
                            if current != self.cwd:
                                self.cwd = current
                                self.save_metadata()
                    except: pass
                else:
                    if self.cwd != self.last_saved_cwd:
                        self.save_metadata()
                        self.last_saved_cwd = self.cwd
            except: pass
            time.sleep(2)

    def attach_client(self, send_func):
        with self.lock:
            self.send_func = send_func
            if self.history:
                clean_hist = self.history.replace(b'\x1b[c', b'') \
                                         .replace(b'\x1b[0c', b'') \
                                         .replace(b'\x1b[6n', b'')
                
                header = struct.pack('!BII', CMD_DATA, self.tab_id, len(clean_hist))
                try:
                    self.send_func(header + clean_hist)
                except: pass

    def detach_client(self):
        with self.lock:
            self.send_func = None

    def read_loop(self):
        # We start fresh on Windows because the injection will refill the history
        mode = 'wb' if (self.is_windows and self.history == b"") else 'ab'
        f_handle = open(self.file_path, mode)
        
        while self.running:
            try:
                if self.is_windows:
                    # WinPty read returns a String, we encode to bytes for network/storage
                    data_str = self.proc.read(1024)
                    data = data_str.encode('utf-8')
                    
                    try:
                        matches = self.win_prompt_re.findall(data)
                        if matches:
                            path_bytes = matches[-1]
                            detected_path = path_bytes.decode('utf-8', errors='ignore').strip()
                            if os.path.isdir(detected_path):
                                self.cwd = detected_path
                    except: pass
                else:
                    data = os.read(self.master_fd, 1024)
                
                if data:
                    with self.lock:
                        self.history += data
                        if len(self.history) > 50000: self.history = self.history[-50000:]
                        
                        try:
                            f_handle.write(data)
                            f_handle.flush()
                        except: pass

                        if self.send_func:
                            header = struct.pack('!BII', CMD_DATA, self.tab_id, len(data))
                            try:
                                self.send_func(header + data)
                            except:
                                self.send_func = None
            except:
                break
        
        f_handle.close()
        
        # Cleanup
        with GLOBAL_LOCK:
            if self.tab_id in GLOBAL_PTYS:
                del GLOBAL_PTYS[self.tab_id]
                # Broadcast removal
                broadcast_tab_list()

            if not self.running:
                if os.path.exists(self.file_path):
                    try: os.remove(self.file_path)
                    except: pass
                meta_path = os.path.join(META_DIR, f"tab_{self.tab_id}.json")
                if os.path.exists(meta_path):
                    try: os.remove(meta_path)
                    except: pass

    def write(self, data):
        if not self.running: return
        try:
            if self.is_windows:
                # WinPty write requires String
                self.proc.write(data)
            else:
                os.write(self.master_fd, data.encode('utf-8'))
        except: pass

    def resize(self, rows, cols):
        if not self.running: return
        try:
            if self.is_windows:
                self.proc.setwinsize(rows, cols)
            else:
                import fcntl, termios
                winsize = struct.pack("HHHH", rows, cols, 0, 0)
                fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ, winsize)
        except: pass

    def kill(self):
        self.running = False
        try:
            if self.is_windows:
                self.proc.close()
            else:
                os.close(self.master_fd)
                self.proc.terminate()
        except: pass

# --- Broadcast Logic ---
def broadcast_tab_list():
    """Sends the list of active tab IDs to all connected clients"""
    with GLOBAL_LOCK:
        active_tabs = sorted(list(GLOBAL_PTYS.keys()))
    
    payload = json.dumps(active_tabs).encode('utf-8')
    header = struct.pack('!BII', CMD_LIST_TABS, 0, len(payload))
    packet = header + payload

    with CLIENTS_LOCK:
        for client in ACTIVE_CLIENTS:
            client.send_raw(packet)

class ClientSession:
    def __init__(self, conn, addr):
        self.conn = conn
        self.addr = addr
        self.write_lock = threading.Lock()
        self.authenticated = False

    def send_raw(self, data):
        with self.write_lock:
            try:
                self.conn.sendall(data)
            except: pass

    def get_or_create_tab(self, req_id=None):
        global NEXT_TAB_ID
        
        broadcast_needed = False
        
        with GLOBAL_LOCK:
            if req_id is not None:
                if req_id in GLOBAL_PTYS:
                    print(f"[{self.addr}] Re-attaching to Active Tab {req_id}")
                    pty = GLOBAL_PTYS[req_id]
                    pty.attach_client(self.send_raw)
                    return pty
                
                # Check for historical data file
                if os.path.exists(os.path.join(STORAGE_DIR, f"tab_{req_id}.dat")):
                    print(f"[{self.addr}] Resurrecting Dead Tab {req_id}")
                    pty = PtyInstance(req_id, restore_mode=True)
                    GLOBAL_PTYS[req_id] = pty
                    pty.attach_client(self.send_raw)
                    if req_id >= NEXT_TAB_ID: NEXT_TAB_ID = req_id + 1
                    broadcast_needed = True
                    # Broadcast happens after lock release
                else:
                    # Fallback if requested ID doesn't exist
                    tid = req_id
                    if tid >= NEXT_TAB_ID: NEXT_TAB_ID = tid + 1
            else:
                tid = NEXT_TAB_ID
                NEXT_TAB_ID += 1

            if req_id is None or req_id not in GLOBAL_PTYS:
                print(f"[{self.addr}] Spawning New Tab {tid}")
                pty = PtyInstance(tid)
                if pty.running:
                    GLOBAL_PTYS[tid] = pty
                    pty.attach_client(self.send_raw)
                    broadcast_needed = True
            else:
                pty = GLOBAL_PTYS[req_id]

        if broadcast_needed:
            broadcast_tab_list()
            
        return pty

    def handle(self):
        try:
            with CLIENTS_LOCK:
                ACTIVE_CLIENTS.append(self)

            while True:
                header = self.conn.recv(5)
                if not header: break
                cmd, tab_id = struct.unpack('!BI', header)

                len_bytes = self.conn.recv(4)
                if not len_bytes: break
                payload_len = struct.unpack('!I', len_bytes)[0]

                payload = b""
                while len(payload) < payload_len:
                    chunk = self.conn.recv(payload_len - len(payload))
                    if not chunk: break
                    payload += chunk

                if cmd == CMD_AUTH:
                    try:
                        if payload.decode('utf-8').strip() == AUTH_TOKEN:
                            self.authenticated = True
                            print(f"[{self.addr}] Authenticated.")
                            # Send initial list
                            broadcast_tab_list()
                            continue
                    except: pass
                    return 

                if not self.authenticated: return

                if cmd == CMD_SYNC:
                    try:
                        client_tabs = json.loads(payload)
                        client_tabs = [int(x) for x in client_tabs if isinstance(x, int)]
                        self.send_raw(struct.pack('!BII', CMD_SYNC_ACK, 0, 0))
                        
                        # Only attach to the first one requested for stream, 
                        # but we acknowledge sync
                        if client_tabs:
                            self.get_or_create_tab(client_tabs[0])
                        else:
                            self.get_or_create_tab()
                    except Exception as e:
                        self.send_raw(struct.pack('!BII', CMD_SYNC_FAIL, 0, 0))

                elif cmd == CMD_NEW_TAB:
                    self.get_or_create_tab()

                elif cmd == CMD_CLOSE_TAB:
                    with GLOBAL_LOCK:
                        if tab_id in GLOBAL_PTYS:
                            GLOBAL_PTYS[tab_id].kill()
                            # Cleanup triggers broadcast in PtyInstance.read_loop

                elif cmd == CMD_DATA:
                    data = payload.decode('utf-8')
                    with GLOBAL_LOCK:
                        if tab_id in GLOBAL_PTYS:
                            GLOBAL_PTYS[tab_id].write(data)

                elif cmd == CMD_RESIZE:
                    if len(payload) == 4:
                        rows, cols = struct.unpack('!HH', payload)
                        with GLOBAL_LOCK:
                            if tab_id in GLOBAL_PTYS:
                                GLOBAL_PTYS[tab_id].resize(rows, cols)

        except ConnectionResetError:
            print(f"[{self.addr}] Disconnected.")
        except Exception as e:
            print(f"[{self.addr}] Error: {e}")
        finally:
            with CLIENTS_LOCK:
                if self in ACTIVE_CLIENTS:
                    ACTIVE_CLIENTS.remove(self)
            with GLOBAL_LOCK:
                for pty in GLOBAL_PTYS.values():
                    if pty.send_func == self.send_raw:
                        pty.detach_client()
            self.conn.close()

    def start(self):
        threading.Thread(target=self.handle, daemon=True).start()

class Server:
    def restore_previous_sessions(self):
        """Scans the storage directory and resurrects tabs found there."""
        global NEXT_TAB_ID
        print("Restoring sessions from disk...")
        files = glob.glob(os.path.join(STORAGE_DIR, "tab_*.dat"))
        for fpath in files:
            try:
                filename = os.path.basename(fpath)
                tid = int(filename.split('_')[1].split('.')[0])
                
                print(f" -> Restoring Tab {tid}")
                pty = PtyInstance(tid, restore_mode=True)
                with GLOBAL_LOCK:
                    GLOBAL_PTYS[tid] = pty
                    if tid >= NEXT_TAB_ID: NEXT_TAB_ID = tid + 1
            except Exception as e:
                print(f"Failed to restore {fpath}: {e}")

    def start(self):
        ensure_storage()
        self.restore_previous_sessions()

        if not os.path.exists("server.crt"):
            print("Generating temporary cert...")
            subprocess.run('openssl req -new -newkey rsa:2048 -days 365 -nodes -x509 -keyout server.key -out server.crt -subj "/CN=127.0.0.1"', shell=True)

        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.load_cert_chain(certfile="server.crt", keyfile="server.key")

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((HOST, PORT))
        s.listen()
        print(f"Multi-Tab Persistent Server listening on {PORT}")
        
        while True:
            try:
                raw, addr = s.accept()
                conn = context.wrap_socket(raw, server_side=True)
                ClientSession(conn, addr).start()
            except Exception as e:
                print(f"Accept Error: {e}")

if __name__ == "__main__":
    Server().start()