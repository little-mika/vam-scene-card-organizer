import os, socket, sys
D=os.path.dirname(os.path.abspath(__file__))
port=None
for p in range(8771,8786):
    s=socket.socket()
    try:
        s.bind(('127.0.0.1',p)); port=p
    except OSError: pass
    finally: s.close()
    if port: break
if not port: sys.exit(2)
open(os.path.join(D,'port.txt'),'w').write(str(port))
print('PORT=%d'%port)
