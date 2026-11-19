import httpx, json
from processforge.domain.models import new_project
from processforge.agent.tools import EngineeringTools
from processforge.agent.orchestrator import SYSTEM_PROMPT

p = new_project("x")
tools = [t.to_openai() for t in EngineeringTools(p).specs()]
prompt = ("Create a mixer with id M1. Create inlet stream F1 into M1: mass flow 2 kg/s, "
          "temperature 20 degC, cp 4.18 kJ/(kg*K). Create inlet stream F2 into M1: mass flow 1 kg/s, "
          "temperature 80 degC, cp 4.18 kJ/(kg*K). Create outlet product stream P1 from M1 "
          "(source M1, target null). Then run the validation.")

for think in [None, False]:
    payload = {"model": "qwen3.5:4b",
               "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": prompt}],
               "stream": False, "tools": tools,
               "options": {"temperature": 0, "num_predict": 768, "num_ctx": 8192}}
    if think is not None:
        payload["think"] = think
    d = httpx.post("http://127.0.0.1:11434/api/chat", json=payload, timeout=600).json()
    m = d.get("message", {})
    tcs = [tc.get("function", {}).get("name") for tc in (m.get("tool_calls") or [])]
    print(f"\n### think={think}  done_reason={d.get('done_reason')}  eval_count={d.get('eval_count')}")
    print("  content :", repr(m.get("content", ""))[:200])
    print("  thinking:", repr(m.get("thinking", ""))[:260])
    print("  tool_calls:", tcs)
