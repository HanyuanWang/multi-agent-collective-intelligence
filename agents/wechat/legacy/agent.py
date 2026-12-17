"""Launch the local agent. Previous probe is preserved under backups/."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]

if __name__=='__main__':
    if len(sys.argv)>1:
        from cli import main
        main()
    else:
        from server import app,PORT
        import uvicorn
        uvicorn.run(app,host='127.0.0.1',port=PORT)
