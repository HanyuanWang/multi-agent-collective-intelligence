"""Wrap the generated settings HTML as a Next.js client page."""
import sys
from pathlib import Path

WRAPPER = ''''use client';
import {{useEffect,useState}} from 'react';
const HTML = {html!r};
const SCRIPT = {script!r};
export default function Page(){{
  const [ready,setReady]=useState(false);
  useEffect(()=>{{
    // Inject the standalone settings document as a same-origin srcdoc frame.
    // Scripts execute inside the frame and call the local /api/os/* proxy.
    setReady(true);
  }},[]);
  return <iframe title="AI 模型设置" srcDoc={{HTML}} style={{{{width:'100%',height:'calc(100vh - 8px)',border:0,display:ready?'block':'none'}}}}/>;
}}
'''


def main(html_path, out_path):
    text = Path(html_path).read_text(encoding="utf-8")
    # Next.js srcdoc iframe executes inline scripts; keep the complete document.
    code = WRAPPER.format(html=text, script="")
    Path(out_path).write_text(code, encoding="utf-8")
    print("wrote", out_path, len(code))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
