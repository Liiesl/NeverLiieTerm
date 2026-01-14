import os
import struct
import threading
import time
from .storage import get_tab_history_path, load_tab_history, load_metadata, save_metadata, delete_tab_files
from ..common.protocol import CMD_DATA

class PtyInstance:
    def __init__(self, tab_id, restore_mode=False, broadcast_callback=None, cleanup_callback=None):
        self.tab_id = tab_id
        self.send_func = None 
        self.history = b""   
        self.running = True
        self.is_windows = os.name == 'nt'
        self.lock = threading.Lock()
        self.broadcast_callback = broadcast_callback
        self.cleanup_callback = cleanup_callback # New callback
        
        self.cwd = load_metadata(tab_id) 
        self.last_saved_cwd = self.cwd
        
        self.win_prompt_re = __import__('re').compile(rb'\[Tab \d+\] (.*?)(?:>|\$)')

        file_path = get_tab_history_path(tab_id)
        
        initial_history = b""
        if os.path.exists(file_path):
            try:
                with open(file_path, 'rb') as f:
                    initial_history = f.read()
            except Exception as e:
                print(f"Error loading history for Tab {tab_id}: {e}")

        try:
            start_dir = self.cwd if self.cwd and os.path.isdir(self.cwd) else None

            if self.is_windows:
                from winpty import PtyProcess
                
                self.proc = PtyProcess.spawn(['cmd.exe'], dimensions=(30, 100), cwd=start_dir)
                os.environ['PROMPT'] = f'[Tab {tab_id}] $P$G'

                if restore_mode and initial_history:
                    # Logic to replay history into visual buffer...
                    replay_file = os.path.abspath(os.path.join("tab_history", f"replay_{tab_id}.tmp"))
                    
                    sep = f"\r\n\x1b[1;30m--- RESTORED SESSION ---\x1b[0m\r\n"
                    
                    with open(replay_file, 'wb') as f:
                        f.write(initial_history + sep.encode('utf-8'))
                    
                    time.sleep(0.1)
                    
                    replay_path_win = replay_file.replace('/', '\\')
                    
                    injection = f'cls && type "{replay_path_win}" && del "{replay_path_win}"\r\n'
                    
                    self.proc.write(injection)
                    
                    self.history = b""
                else:
                    self.history = initial_history

            else:
                import pty
                self.history = initial_history
                self.master_fd, self.slave_fd = pty.openpty()
                self.proc = __import__('subprocess').Popen(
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
                                save_metadata(self.tab_id, self.cwd)
                    except:
                        pass
                else:
                    if self.cwd != self.last_saved_cwd:
                        save_metadata(self.tab_id, self.cwd)
                        self.last_saved_cwd = self.cwd
            except:
                pass
            time.sleep(2)

    def attach_client(self, send_func):
        with self.lock:
            self.send_func = send_func
            if self.history:
                # Clean up query codes before sending history
                clean_hist = self.history.replace(b'\x1b[c', b'') \
                                         .replace(b'\x1b[0c', b'') \
                                         .replace(b'\x1b[6n', b'')
                
                header = struct.pack('!BII', CMD_DATA, self.tab_id, len(clean_hist))
                try:
                    self.send_func(header + clean_hist)
                except:
                    pass

    def detach_client(self):
        with self.lock:
            self.send_func = None

    def read_loop(self):
        mode = 'wb' if (self.is_windows and self.history == b"") else 'ab'
        file_path = get_tab_history_path(self.tab_id)
        
        # Ensure directory exists before opening
        try:
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            f_handle = open(file_path, mode)
        except Exception as e:
            print(f"Failed to open history file for Tab {self.tab_id}: {e}")
            f_handle = None
        
        while self.running:
            try:
                if self.is_windows:
                    data_str = self.proc.read(1024)
                    data = data_str.encode('utf-8')
                    
                    # Windows Prompt sniffing for CWD
                    try:
                        matches = self.win_prompt_re.findall(data)
                        if matches:
                            path_bytes = matches[-1]
                            detected_path = path_bytes.decode('utf-8', errors='ignore').strip()
                            if os.path.isdir(detected_path):
                                self.cwd = detected_path
                    except:
                        pass
                else:
                    data = os.read(self.master_fd, 1024)
                
                if data:
                    with self.lock:
                        self.history += data
                        if len(self.history) > 50000:
                            self.history = self.history[-50000:]
                        
                        if f_handle:
                            try:
                                f_handle.write(data)
                                f_handle.flush()
                            except:
                                pass

                        if self.send_func:
                            header = struct.pack('!BII', CMD_DATA, self.tab_id, len(data))
                            try:
                                self.send_func(header + data)
                            except:
                                self.send_func = None
            except:
                # This breaks when process dies
                break
        
        # 1. Close the file handle FIRST
        if f_handle:
            f_handle.close()
        
        # 2. Delete files from disk
        delete_tab_files(self.tab_id)

        # 3. Notify Server Main to remove from dictionary and update clients
        if self.cleanup_callback:
            self.cleanup_callback(self.tab_id)
        elif self.broadcast_callback:
            # Fallback if cleanup wasn't provided (shouldn't happen with new code)
            self.broadcast_callback()

    def write(self, data):
        if not self.running:
            return
        try:
            if self.is_windows:
                self.proc.write(data)
            else:
                os.write(self.master_fd, data.encode('utf-8'))
        except:
            pass

    def resize(self, rows, cols):
        if not self.running:
            return
        try:
            if self.is_windows:
                self.proc.setwinsize(rows, cols)
            else:
                import fcntl, termios
                winsize = struct.pack("HHHH", rows, cols, 0, 0)
                fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ, winsize)
        except:
            pass

    def kill(self):
        self.running = False
        try:
            if self.is_windows:
                self.proc.close()
            else:
                os.close(self.master_fd)
                self.proc.terminate()
        except:
            pass