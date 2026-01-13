import sys
import os
import socket
import subprocess
import threading
import time
import argparse

# --- CONFIGURATION ---
HOST = '127.0.0.1'
PORT = 65432
HISTORY_LIMIT = 50000

# ==========================================
# PART 1: THE BACKGROUND SERVER LOGIC
# ==========================================
class ShellServer:
    def __init__(self):
        self.clients = []
        self.history = b""
        
        # Determine OS Shell
        if os.name == 'nt':
            self.shell_cmd = 'cmd.exe'
        else:
            self.shell_cmd = os.environ.get('SHELL', '/bin/bash')

        # Start Shell Process (Unbuffered)
        self.process = subprocess.Popen(
            self.shell_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            shell=False,
            bufsize=0
        )

    def handle_client(self, conn, addr):
        self.clients.append(conn)
        try:
            # Send history upon connection
            if self.history:
                conn.sendall(self.history)
            
            while True:
                data = conn.recv(1024)
                if not data: break
                if self.process.poll() is None:
                    self.process.stdin.write(data)
                    self.process.stdin.flush()
        except:
            pass
        finally:
            if conn in self.clients:
                self.clients.remove(conn)
            conn.close()

    def read_shell_output(self):
        while True:
            if self.process.poll() is not None: break
            try:
                char = self.process.stdout.read(1)
                if char:
                    self.history += char
                    if len(self.history) > HISTORY_LIMIT:
                        self.history = self.history[-HISTORY_LIMIT:]
                    
                    # Broadcast
                    for client in self.clients[:]:
                        try:
                            client.sendall(char)
                        except:
                            self.clients.remove(client)
            except:
                break

    def start(self):
        # Start output reader thread
        threading.Thread(target=self.read_shell_output, daemon=True).start()
        
        # Start Socket Server
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind((HOST, PORT))
        server.listen()
        
        while True:
            conn, addr = server.accept()
            threading.Thread(target=self.handle_client, args=(conn, addr), daemon=True).start()

# ==========================================
# PART 2: THE GUI CLIENT LOGIC
# ==========================================
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QLineEdit, QTextEdit
from PySide6.QtNetwork import QTcpSocket
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont, QTextCursor

class TerminalGUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Persistent Terminal")
        self.resize(800, 600)
        
        # Layout
        self.central = QWidget()
        self.setCentralWidget(self.central)
        self.layout = QVBoxLayout(self.central)
        self.layout.setContentsMargins(0,0,0,0)
        
        # Widgets
        font = QFont("Consolas" if os.name == 'nt' else "Monospace", 10)
        self.out = QTextEdit()
        self.out.setReadOnly(True)
        self.out.setFont(font)
        self.out.setStyleSheet("background-color: #1e1e1e; color: #ccc; border: none;")
        
        self.inp = QLineEdit()
        self.inp.setFont(font)
        self.inp.setStyleSheet("background-color: #252526; color: #ccc; border: none; padding: 5px;")
        self.inp.setPlaceholderText("Connecting...")
        self.inp.returnPressed.connect(self.send_cmd)
        
        self.layout.addWidget(self.out)
        self.layout.addWidget(self.inp)
        
        # Network
        self.socket = QTcpSocket(self)
        self.socket.readyRead.connect(self.read_data)
        self.socket.connected.connect(self.on_connect)
        self.socket.disconnected.connect(self.on_disconnect)
        self.socket.errorOccurred.connect(self.check_server_status)
        
        # Initial Connect
        self.socket.connectToHost(HOST, PORT)

    def check_server_status(self):
        """If connection fails, spawn the server background process."""
        if self.socket.state() == QTcpSocket.UnconnectedState:
            self.out.append("<i>Server not running. Spawning background process...</i>")
            spawn_detached_server()
            # Retry connection in 1.5 seconds
            QTimer.singleShot(1500, lambda: self.socket.connectToHost(HOST, PORT))

    def on_connect(self):
        self.inp.setPlaceholderText("Type command...")
        self.inp.setFocus()
        self.out.append("<i>Connected.</i>\n")

    def on_disconnect(self):
        self.out.append("<i>Disconnected.</i>")

    def read_data(self):
        data = self.socket.readAll().data()
        try:
            text = data.decode('utf-8')
        except:
            text = data.decode('cp437', errors='replace')
            
        cur = self.out.textCursor()
        cur.movePosition(QTextCursor.End)
        cur.insertText(text)
        self.out.setTextCursor(cur)

    def send_cmd(self):
        cmd = self.inp.text() + "\n"
        self.socket.write(cmd.encode())
        self.inp.clear()

# ==========================================
# PART 3: SELF-SPAWNING & ENTRY POINT
# ==========================================

def spawn_detached_server():
    """Launches THIS same script in server mode, detached from this process."""
    # We use sys.executable to ensure we use the same python interpreter
    # We pass the current file path
    # We add the flag --server
    cmd = [sys.executable, os.path.abspath(__file__), "--server"]

    if os.name == 'nt':
        # Windows: Create detached process (no console window)
        DETACHED_PROCESS = 0x00000008
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        subprocess.Popen(cmd, creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP, 
                         close_fds=True)
    else:
        # Linux/Mac: Start new session
        subprocess.Popen(cmd, start_new_session=True, close_fds=True)

if __name__ == "__main__":
    # Check arguments to decide mode
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", action="store_true", help="Run in server mode")
    args = parser.parse_args()

    if args.server:
        # --- SERVER MODE ---
        # Hide console window immediately on Windows if accidentally shown
        if os.name == 'nt':
            import ctypes
            try:
                ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(), 0)
            except: pass
            
        srv = ShellServer()
        srv.start()
    else:
        # --- GUI MODE ---
        app = QApplication(sys.argv)
        gui = TerminalGUI()
        gui.show()
        sys.exit(app.exec())