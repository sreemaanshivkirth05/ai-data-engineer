"""Run the suite with deterministic planning and outbound sockets disabled."""
import os
from pathlib import Path
import socket
import sys
import unittest


def main():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    os.chdir(root)
    os.environ['MODEL_PROVIDER'] = 'deterministic'
    os.environ['ENVIRONMENT'] = 'local'
    for name in ('OPENAI_API_KEY', 'HF_TOKEN'):
        os.environ.pop(name, None)

    def blocked(*args, **kwargs):
        raise RuntimeError('Offline tests prohibit outbound connections')

    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked
    suite = unittest.defaultTestLoader.discover(str(root / 'tests'), pattern='test_*.py')
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
