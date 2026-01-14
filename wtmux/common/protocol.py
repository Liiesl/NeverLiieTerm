import struct

CMD_AUTH      = 0x00
CMD_DATA      = 0x01
CMD_RESIZE    = 0x02
CMD_NEW_TAB   = 0x03
CMD_CLOSE_TAB = 0x04
CMD_SYNC      = 0x05
CMD_SYNC_ACK  = 0x06
CMD_SYNC_FAIL = 0x07
CMD_LIST_TABS = 0x08

def pack_msg(cmd, tid, payload=b""):
    if isinstance(payload, str):
        payload = payload.encode('utf-8')
    return struct.pack('!BII', cmd, tid, len(payload)) + payload

def unpack_header(buffer):
    if len(buffer) < 9:
        return None, None, None
    cmd, tid, length = struct.unpack('!BII', buffer[:9])
    return cmd, tid, length
