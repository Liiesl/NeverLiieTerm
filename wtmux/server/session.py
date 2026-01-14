import struct
import json
import threading
from .pty_manager import PtyInstance
from .storage import get_tab_history_path
from ..common.protocol import CMD_AUTH, CMD_DATA, CMD_NEW_TAB, CMD_CLOSE_TAB, CMD_SYNC, CMD_SYNC_ACK, CMD_SYNC_FAIL, CMD_RESIZE

class ClientSession:
    def __init__(self, conn, addr, global_ptys, global_lock, clients_lock, 
                 next_tab_id_ref, active_clients_ref, broadcast_callback, cleanup_callback):
        self.conn = conn
        self.addr = addr
        self.write_lock = threading.Lock()
        self.authenticated = False
        self.global_ptys = global_ptys
        self.global_lock = global_lock
        self.clients_lock = clients_lock
        self.next_tab_id_ref = next_tab_id_ref
        self.active_clients_ref = active_clients_ref
        self.broadcast_callback = broadcast_callback
        self.cleanup_callback = cleanup_callback # Store the callback

    def send_raw(self, data):
        with self.write_lock:
            try:
                self.conn.sendall(data)
            except:
                pass

    def get_or_create_tab(self, req_id=None):
        broadcast_needed = False
        
        with self.global_lock:
            if req_id is not None:
                if req_id in self.global_ptys:
                    print(f"[{self.addr}] Re-attaching to Active Tab {req_id}")
                    pty = self.global_ptys[req_id]
                    pty.attach_client(self.send_raw)
                    return pty
                
                if get_tab_history_path(req_id):
                    print(f"[{self.addr}] Resurrecting Dead Tab {req_id}")
                    # Pass cleanup callback on resurrection
                    pty = PtyInstance(req_id, restore_mode=True, 
                                      broadcast_callback=self.broadcast_callback,
                                      cleanup_callback=self.cleanup_callback)
                    self.global_ptys[req_id] = pty
                    pty.attach_client(self.send_raw)
                    if req_id >= self.next_tab_id_ref[0]:
                        self.next_tab_id_ref[0] = req_id + 1
                    broadcast_needed = True
                else:
                    tid = req_id
                    if tid >= self.next_tab_id_ref[0]:
                        self.next_tab_id_ref[0] = tid + 1
            else:
                tid = self.next_tab_id_ref[0]
                self.next_tab_id_ref[0] += 1

            if req_id is None or req_id not in self.global_ptys:
                print(f"[{self.addr}] Spawning New Tab {tid}")
                # Pass cleanup callback on new creation
                pty = PtyInstance(tid, broadcast_callback=self.broadcast_callback,
                                  cleanup_callback=self.cleanup_callback)
                if pty.running:
                    self.global_ptys[tid] = pty
                    pty.attach_client(self.send_raw)
                    broadcast_needed = True
            else:
                pty = self.global_ptys[req_id]

        if broadcast_needed:
            self.broadcast_callback()
            
        return pty

    def handle(self):
        try:
            with self.clients_lock:
                self.active_clients_ref.append(self)

            while True:
                header = self.conn.recv(5)
                if not header:
                    break
                cmd, tab_id = struct.unpack('!BI', header)

                len_bytes = self.conn.recv(4)
                if not len_bytes:
                    break
                payload_len = struct.unpack('!I', len_bytes)[0]

                payload = b""
                while len(payload) < payload_len:
                    chunk = self.conn.recv(payload_len - len(payload))
                    if not chunk:
                        break
                    payload += chunk

                if cmd == CMD_AUTH:
                    try:
                        if payload.decode('utf-8').strip() == self.auth_token:
                            self.authenticated = True
                            print(f"[{self.addr}] Authenticated.")
                            self.broadcast_callback()
                            continue
                    except:
                        pass
                    return 

                if not self.authenticated:
                    return

                if cmd == CMD_SYNC:
                    try:
                        client_tabs = json.loads(payload)
                        client_tabs = [int(x) for x in client_tabs if isinstance(x, int)]
                        self.send_raw(struct.pack('!BII', CMD_SYNC_ACK, 0, 0))
                        
                        if client_tabs:
                            self.get_or_create_tab(client_tabs[0])
                        else:
                            self.get_or_create_tab()
                    except Exception as e:
                        self.send_raw(struct.pack('!BII', CMD_SYNC_FAIL, 0, 0))

                elif cmd == CMD_NEW_TAB:
                    self.get_or_create_tab()

                elif cmd == CMD_CLOSE_TAB:
                    with self.global_lock:
                        if tab_id in self.global_ptys:
                            # We just kill it here. The pty thread will finish, 
                            # trigger the cleanup_callback, remove itself from global_ptys, 
                            # delete the files, and broadcast the list.
                            self.global_ptys[tab_id].kill()

                elif cmd == CMD_DATA:
                    data = payload.decode('utf-8')
                    with self.global_lock:
                        if tab_id in self.global_ptys:
                            self.global_ptys[tab_id].write(data)

                elif cmd == CMD_RESIZE:
                    if len(payload) == 4:
                        rows, cols = struct.unpack('!HH', payload)
                        with self.global_lock:
                            if tab_id in self.global_ptys:
                                self.global_ptys[tab_id].resize(rows, cols)

        except ConnectionResetError:
            print(f"[{self.addr}] Disconnected.")
        except Exception as e:
            print(f"[{self.addr}] Error: {e}")
        finally:
            with self.clients_lock:
                if self in self.active_clients_ref:
                    self.active_clients_ref.remove(self)
            # Remove this specific client connection from the PTY, 
            # but do NOT kill the PTY (persistency).
            with self.global_lock:
                for pty in self.global_ptys.values():
                    if pty.send_func == self.send_raw:
                        pty.detach_client()
            self.conn.close()

    def start(self):
        threading.Thread(target=self.handle, daemon=True).start()