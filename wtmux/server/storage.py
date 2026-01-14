import os
import json

STORAGE_DIR = "tab_history"
META_DIR = "tab_meta"

def ensure_storage():
    if not os.path.exists(STORAGE_DIR):
        os.makedirs(STORAGE_DIR)
    if not os.path.exists(META_DIR):
        os.makedirs(META_DIR)

def get_tab_history_path(tab_id):
    return os.path.join(STORAGE_DIR, f"tab_{tab_id}.dat")

def get_tab_metadata_path(tab_id):
    return os.path.join(META_DIR, f"tab_{tab_id}.json")

def load_metadata(tab_id):
    meta_path = get_tab_metadata_path(tab_id)
    if os.path.exists(meta_path):
        try:
            with open(meta_path, 'r') as f:
                return json.load(f).get("cwd")
        except:
            pass
    return None

def save_metadata(tab_id, cwd):
    if not cwd:
        return
    meta_path = get_tab_metadata_path(tab_id)
    try:
        with open(meta_path, 'w') as f:
            json.dump({"cwd": cwd}, f)
    except:
        pass

def load_tab_history(tab_id):
    file_path = get_tab_history_path(tab_id)
    if os.path.exists(file_path):
        try:
            with open(file_path, 'rb') as f:
                return f.read()
        except Exception as e:
            print(f"Error loading history for Tab {tab_id}: {e}")
    return b""

def delete_tab_files(tab_id):
    file_path = get_tab_history_path(tab_id)
    meta_path = get_tab_metadata_path(tab_id)
    if os.path.exists(file_path):
        try:
            os.remove(file_path)
        except:
            pass
    if os.path.exists(meta_path):
        try:
            os.remove(meta_path)
        except:
            pass
