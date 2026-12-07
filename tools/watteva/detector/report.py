#!/usr/bin/env python3
"""Render `results.json` from `evaluate.py` (and optional `tinygrad_check.json`) as Markdown tables.

  python -m tools.watteva.detector.report --results <archive>/detector/results.json \\
    --tinygrad <archive>/detector/tinygrad_check.json --out <archive>/detector/results.md
"""

import argparse
import json
from pathlib import Path
from typing import Any

CAT_TITLES = {
  "osm_signal_stop": "OSM signal, truck stopped",
  "osm_signal_green_pass": "OSM signal, passed at speed",
  "osm_stop_sign": "OSM stop sign",
}


def _fmt(v: Any) -> str:
  if v is None:
    return "–"
  if isinstance(v, float):
    return f"{v:.2f}".rstrip("0").rstrip(".") if abs(v) < 10 else f"{v:.0f}"
  return str(v)


def _pct(x: float | None) -> str:
  return "–" if x is None else f"{100.0 * x:.0f}%"


def render(results: dict[str, Any], tg: list[dict[str, Any]] | None = None) -> str:
  cands = results["candidates"]
  acc = results["proxy_accuracy"]
  lat = results["host_cpu_latency"]
  ref = results["comma_reference"]
  tg_by = {r["candidate"]: r for r in (tg or [])}
  out: list[str] = []
  out.append("# C4 detector feasibility: offline results\n")
  out.append(
    f"Routes {', '.join(results['routes'])}; {results['total_frames_decoded']} frames at {results['sample_fps']} fps; "
    + f"{results['segments_processed']} segments in {results['wall_s']:.0f} s"
    + (" (**truncated by budget**)" if results["truncated"] else "")
    + ". All accuracy figures are **proxy, unverified by eye**.\n"
  )

  out.append("## Candidates\n")
  out.append("| Model | License | Params (M) | GMACs (GFLOPs) at input | ONNX | tinygrad (host check) | Est. comma GPU ms |")
  out.append("|---|---|---:|---:|---|---|---:|")
  for k, c in cands.items():
    t = tg_by.get(k)
    tg_s = c["tinygrad_status"] if t is None else (
      f"ok, {t.get('kernels_per_call')} kernels, max diff {t.get('max_abs_diff_vs_ort')}" if t["status"] == "ok" else f"fail: {t['error']}"
    )
    lo, hi = c["est_comma_gpu_ms_range"]
    out.append(
      f"| {c['display_name']} | {c['license_spdx']} | {c['params_m']:.2f} | {c['gmacs']:.2f} ({c['gflops']:.1f}) | "
      + f"{c['onnx_export']} | {tg_s} | {lo:.0f}–{hi:.0f} |"
    )
  out.append(
    f"\nComma estimate = GMACs × measured ms/GMAC of the driving model ({ref['driving_model_ms']:.0f} ms) "
    + f"and DM model ({ref['dm_model_ms']:.0f} ms). Driving + DM already use about "
    + f"{ref['driving_model_ms'] + ref['dm_model_ms']:.0f} of every {ref['frame_budget_ms']:.0f} ms frame.\n"
  )

  out.append("## Proxy recall (OSM-mapped controls)\n")
  out.append(f"A hit is a box of the right class within {results['gate_m']:.0f} m before the control or while stopped/after it.\n")
  out.append("| Model | Category | n | Recall @default | @0.5 | @0.6 | ≥2 frames @0.5 | Wrong class only | Median first detection (m) |")
  out.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
  for k, m in acc.items():
    for cat, title in CAT_TITLES.items():
      e = m[cat]
      out.append(
        f"| {k} | {title} | {e['n']} | {_pct(e['recall_at_default'])} | {_pct(e['recall_at'].get('0.5'))} | "
        + f"{_pct(e['recall_at'].get('0.6'))} | {_pct(e['recall_2frames_at'].get('0.5'))} | "
        + f"{e['wrong_class_only_at_default']} | {_fmt(e['median_first_detection_m'])} |"
      )

  out.append("\n## Light colour (proxy)\n")
  out.append("| Model | Stopped at signal, no lead: majority red/yellow | Departure, no lead: majority green | Passed at speed: majority green | ... red |")
  out.append("|---|---:|---:|---:|---:|")
  for k, m in acc.items():
    s, g = m["osm_signal_stop"], m["osm_signal_green_pass"]
    out.append(
      f"| {k} | {s['majority_red_or_yellow_while_stopped_no_lead']} | {s['majority_green_near_departure_no_lead']} | "
      + f"{g['majority_green_on_approach']} | {g['majority_red_on_approach']} |"
    )

  out.append("\n## Open-highway negatives (no OSM control within one segment, ≥ 20 m/s)\n")
  hw0 = next(iter(acc.values()))["open_highway_negatives"]
  out.append(f"{hw0['n_segments']} segments, {hw0['minutes']} min. Any traffic-light box counts as a false positive.\n")
  out.append("| Model | TL FP frames /1k @default | @0.5 | @0.6 | FP episodes/h @0.5 | ≥2-frame episodes/h @0.5 | @0.6 | Stop-sign FP frames /1k @default |")
  out.append("|---|---:|---:|---:|---:|---:|---:|---:|")
  for k, m in acc.items():
    h = m["open_highway_negatives"]
    out.append(
      f"| {k} | {_fmt(h['tl_fp_frames_per_1k@default'])} | {_fmt(h['tl_fp_frames_per_1k@0.5'])} | {_fmt(h['tl_fp_frames_per_1k@0.6'])} | "
      + f"{_fmt(h['tl_fp_episodes_per_hour@0.5'])} | {_fmt(h['tl_fp_2frame_episodes_per_hour@0.5'])} | "
      + f"{_fmt(h['tl_fp_2frame_episodes_per_hour@0.6'])} | {_fmt(h['ss_fp_frames_per_1k@default'])} |"
    )
  out.append("\nBy lighting (traffic-light FP):\n")
  out.append("| Model | Lighting | Segments | FP frames /1k @0.5 | ≥2-frame episodes/h @0.5 | @0.6 |")
  out.append("|---|---|---:|---:|---:|---:|")
  for k, m in acc.items():
    for light, b in m["open_highway_negatives"]["by_lighting"].items():
      out.append(
        f"| {k} | {light} | {b['segments']} | {_fmt(b['tl_fp_frames_per_1k@0.5'])} | "
        + f"{_fmt(b['tl_fp_2frame_episodes_per_hour@0.5'])} | {_fmt(b['tl_fp_2frame_episodes_per_hour@0.6'])} |"
      )

  out.append("\n## Events by lighting (hits at default threshold / n)\n")
  out.append("| Model | " + " | ".join(CAT_TITLES.values()) + " |")
  out.append("|---|" + "---|" * len(CAT_TITLES))
  for k, m in acc.items():
    cells = []
    for cat in CAT_TITLES:
      bl = m[cat]["by_lighting"]
      cells.append(", ".join(f"{light} {v['hits_at_default']}/{v['n']}" for light, v in bl.items()))
    out.append(f"| {k} | " + " | ".join(cells) + " |")

  out.append("\n## Host CPU latency (this host, x86, ONNXRuntime, real 1344x760 frames)\n")
  out.append("| Model | infer p50 1 thread (ms) | total p50 1 thread | infer p50 4 threads | total p50 4 threads |")
  out.append("|---|---:|---:|---:|---:|")
  for k, s in lat.items():
    out.append(f"| {k} | {s['1t_infer_p50_ms']} | {s['1t_total_p50_ms']} | {s['4t_infer_p50_ms']} | {s['4t_total_p50_ms']} |")
  out.append("\nTotal includes resize/normalise, decode, NMS and the colour heuristic.\n")
  out.append(f"Contact sheet for spot-checking: `{results['contact_sheet_html']}`\n")
  return "\n".join(out)


def main() -> None:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--results", type=Path, required=True)
  p.add_argument("--tinygrad", type=Path, default=None)
  p.add_argument("--out", type=Path, default=None)
  a = p.parse_args()
  results = json.loads(a.results.read_text(encoding="utf-8"))
  tg = json.loads(a.tinygrad.read_text(encoding="utf-8")) if a.tinygrad and a.tinygrad.exists() else None
  text = render(results, tg)
  if a.out is not None:
    a.out.write_text(text + "\n", encoding="utf-8")
  print(text)


if __name__ == "__main__":
  main()
