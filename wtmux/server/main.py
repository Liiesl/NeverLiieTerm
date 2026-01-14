import os
import socket
import ssl
import subprocess
import glob
import threading
import struct
import json
import time
from .pty_manager import PtyInstance
from .storage import ensure_storage
from .session import ClientSession
from ..common.config import HOST, PORT, AUTH_TOKEN
from ..common.protocol import CMD_LIST_TABS

GLOBAL_PTYS = {}
GLOBAL_LOCK = threading.Lock()
ACTIVE_CLIENTS = []
CLIENTS_LOCK = threading.Lock()
NEXT_TAB_ID = [1]

def broadcast_tab_list():
    """Sends the current list of active tabs to all connected clients."""
    with GLOBAL_LOCK:
        active_tabs = sorted(list(GLOBAL_PTYS.keys()))
    
    payload = json.dumps(active_tabs).encode('utf-8')
    header = struct.pack('!BII', CMD_LIST_TABS, 0, len(payload))
    packet = header + payload

    with CLIENTS_LOCK:
        for client in list(ACTIVE_CLIENTS):
            client.send_raw(packet)

def cleanup_tab_resources(tab_id):
    """Removes the tab from memory and updates clients."""
    print(f"Cleaning up resources for Tab {tab_id}")
    with GLOBAL_LOCK:
        if tab_id in GLOBAL_PTYS:
            del GLOBAL_PTYS[tab_id]
    broadcast_tab_list()

class Server:
    def __init__(self):
        self.running = False
        self.sock = None
        self.context = None

    def restore_previous_sessions(self):
        global GLOBAL_PTYS, NEXT_TAB_ID
        print("Restoring sessions from disk...")
        files = glob.glob(os.path.join("tab_history", "tab_*.dat"))
        for fpath in files:
            try:
                filename = os.path.basename(fpath)
                tid = int(filename.split('_')[1].split('.')[0])
                
                print(f" -> Restoring Tab {tid}")
                pty = PtyInstance(tid, restore_mode=True, 
                                  broadcast_callback=broadcast_tab_list,
                                  cleanup_callback=cleanup_tab_resources)
                with GLOBAL_LOCK:
                    GLOBAL_PTYS[tid] = pty
                    if tid >= NEXT_TAB_ID[0]:
                        NEXT_TAB_ID[0] = tid + 1
            except Exception as e:
                print(f"Failed to restore {fpath}: {e}")

    def stop(self):
        """Signals the server loop to stop."""
        print("Stopping server...")
        self.running = False
        if self.sock:
            try:
                self.sock.close()
            except:
                pass

    def start(self):
        ensure_storage()
        self.restore_previous_sessions()

        if not os.path.exists("server.crt"):
            print("Generating temporary cert...")
            subprocess.run('openssl req -new -newkey rsa:2048 -days 365 -nodes -x509 -keyout server.key -out server.crt -subj "/CN=127.0.0.1"', shell=True)

        self.context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.context.load_cert_chain(certfile="server.crt", keyfile="server.key")

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        
        try:
            self.sock.bind((HOST, PORT))
            self.sock.listen()
            # SET TIMEOUT: This allows the loop to cycle and check self.running
            self.sock.settimeout(1.0) 
            print(f"Multi-Tab Persistent Server listening on {PORT}")
            
            self.running = True
            while self.running:
                try:
                    raw, addr = self.sock.accept()
                    # Reset timeout for the client socket operation if needed, 
                    # but usually wrapping handles it.
                    conn = self.context.wrap_socket(raw, server_side=True)
                    
                    session = ClientSession(
                        conn, 
                        addr, 
                        GLOBAL_PTYS, 
                        GLOBAL_LOCK, 
                        CLIENTS_LOCK, 
                        NEXT_TAB_ID, 
                        ACTIVE_CLIENTS,
                        broadcast_tab_list,
                        cleanup_tab_resources
                    )
                    session.auth_token = AUTH_TOKEN
                    session.start()
                except socket.timeout:
                    # This is normal, just loop back and check self.running
                    continue
                except OSError:
                    # Socket likely closed by stop() method
                    break
                except Exception as e:
                    print(f"Accept Error: {e}")
        except Exception as e:
            print(f"Server Startup Error: {e}")
        finally:
            self.running = False
            print("Server stopped.")

if __name__ == "__main__":
    Server().start()