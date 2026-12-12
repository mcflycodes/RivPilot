#!/usr/bin/env python3
"""Render `results.json` from `evaluate.py` (and optional `tinygrad_check.json`) as Markdown tables.

  python -m tools.rivpilot.detector.report --results <archive>/detector/results.json \\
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


def _ratio(num_den: str, eligible: int | None, read: int | None, what: str) -> str:
  """'6/6 (of 7 eligible; 1 with no <what>)' so a denominator never hides the windows it dropped."""
  if eligible is None or read is None:
    return num_den
  missing = eligible - read
  return f"{num_den} (of {eligible} eligible" + (f"; {missing} with no {what})" if missing else ")")


def _per_hour(rate: float | None, count: int | None, minutes: float) -> str:
  if rate is None:
    return "–"
  return f"{_fmt(rate)} ({count} in {minutes:g} min)" if count is not None else _fmt(rate)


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
  out.append("| Model | License | Params (M) | GMACs (GFLOPs) at input | ONNX | tinygrad (host check) | Planning heuristic: comma GPU ms (unvalidated) |")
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
    f"\nThe heuristic scales GMACs by the measured ms/GMAC of the driving model ({ref['driving_model_ms']:.0f} ms per frame, measured with "
    + "the GWM V9 model and attributed to the stock graph's MAC count: a mismatched-model caveat) and the DM model "
    + f"({ref['dm_model_ms']:.0f} ms). It is an unvalidated planning number, not a timing bound; only the parked on-device "
    + f"benchmark can measure it. The two model times sum to about {ref['driving_model_ms'] + ref['dm_model_ms']:.0f} ms per "
    + f"{ref['frame_budget_ms']:.0f} ms frame, but they run in separate processes and overlap, so that sum is not GPU occupancy.\n"
  )

  out.append("## Proxy approach recall (OSM-mapped controls)\n")
  out.append(
    f"Approach only: a hit is a box of the right class before the control, within {results['gate_m']:.0f} m of it, with the distance "
    + "known from the qlog. Windows without a known approach distance are excluded from these columns (n eligible / n). "
    + "'≥2 frames' needs two detections at most 1 s apart whose boxes overlap (same object). "
    + "Dwell/departure (frames at or after the control) is reported separately below.\n"
  )
  out.append("| Model | Category | n eligible / n | Recall @default | @0.5 | @0.6 | ≥2 frames @0.5 | Wrong class only | Median first detection (m) |")
  out.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
  for k, m in acc.items():
    for cat, title in CAT_TITLES.items():
      e = m[cat]
      out.append(
        f"| {k} | {title} | {e.get('n_eligible', e['n'])} / {e['n']} | {_pct(e['recall_at_default'])} | {_pct(e['recall_at'].get('0.5'))} | "
        + f"{_pct(e['recall_at'].get('0.6'))} | {_pct(e['recall_2frames_at'].get('0.5'))} | "
        + f"{e['wrong_class_only_at_default']} | {_fmt(e['median_first_detection_m'])} |"
      )
  out.append("\nDwell / departure / pass-through (frames at or after the control, not distance-gated), hits at the default threshold:\n")
  out.append("| Model | Category | n with frames | Hits after the control | Hits in any phase / n |")
  out.append("|---|---|---:|---:|---:|")
  for k, m in acc.items():
    for cat, title in CAT_TITLES.items():
      e = m[cat]
      out.append(
        f"| {k} | {title} | {e.get('n_with_after_frames', '–')} | {e.get('after_hits_at_default', '–')} | "
        + f"{e.get('any_phase_hits_at_default', '–')} / {e['n']} |"
      )

  out.append("\n## Light colour (proxy)\n")
  out.append(
    "Majority colour of the boxes in the phase; 'eligible' counts the windows in scope and the windows whose boxes had no "
    + "readable colour are shown.\n"
  )
  out.append(
    "| Model | Stopped at signal, no lead: majority red-or-yellow | Departure, no lead: majority green | "
    + "Passed at speed: majority green | ... majority red |"
  )
  out.append("|---|---:|---:|---:|---:|")
  what = "colour read"
  for k, m in acc.items():
    s, g = m["osm_signal_stop"], m["osm_signal_green_pass"]
    stopped = _ratio(s["majority_red_or_yellow_while_stopped_no_lead"], s.get("n_no_lead"), s.get("n_no_lead_stopped_colour_read"), what)
    depart = _ratio(s["majority_green_near_departure_no_lead"], s.get("n_no_lead"), s.get("n_no_lead_departure_colour_read"), what)
    green = _ratio(g["majority_green_on_approach"], g.get("n"), g.get("n_approach_colour_read"), what)
    red = _ratio(g["majority_red_on_approach"], g.get("n"), g.get("n_approach_colour_read"), what)
    out.append(f"| {k} | {stopped} | {depart} | {green} | {red} |")

  out.append("\n## Open-highway negatives (no OSM control within one segment, ≥ 20 m/s)\n")
  hw0 = next(iter(acc.values()))["open_highway_negatives"]
  mins = hw0["minutes"]
  out.append(
    f"{hw0['n_segments']} segments, {mins} min. Any traffic-light box counts as a false positive. Rates per hour are extrapolated "
    + f"from {mins} minutes, so the raw episode count is shown next to each rate; a '≥2-frame' episode needs two frames at most 1 s "
    + "apart whose boxes overlap.\n"
  )
  out.append("| Model | TL FP frames /1k @default | @0.5 | @0.6 | FP episodes/h @0.5 | ≥2-frame episodes/h @0.5 | @0.6 | Stop-sign FP frames /1k @default |")
  out.append("|---|---:|---:|---:|---:|---:|---:|---:|")
  for k, m in acc.items():
    h = m["open_highway_negatives"]
    out.append(
      f"| {k} | {_fmt(h['tl_fp_frames_per_1k@default'])} | {_fmt(h['tl_fp_frames_per_1k@0.5'])} | {_fmt(h['tl_fp_frames_per_1k@0.6'])} | "
      + f"{_per_hour(h['tl_fp_episodes_per_hour@0.5'], h.get('tl_fp_episodes@0.5'), mins)} | "
      + f"{_per_hour(h['tl_fp_2frame_episodes_per_hour@0.5'], h.get('tl_fp_2frame_episodes@0.5'), mins)} | "
      + f"{_per_hour(h['tl_fp_2frame_episodes_per_hour@0.6'], h.get('tl_fp_2frame_episodes@0.6'), mins)} | {_fmt(h['ss_fp_frames_per_1k@default'])} |"
    )
  out.append("\nBy lighting (traffic-light FP):\n")
  out.append("| Model | Lighting | Segments | FP frames /1k @0.5 | ≥2-frame episodes/h @0.5 | @0.6 |")
  out.append("|---|---|---:|---:|---:|---:|")
  for k, m in acc.items():
    for light, b in m["open_highway_negatives"]["by_lighting"].items():
      lmins = round(b["frames"] / results["sample_fps"] / 60.0, 1) if b.get("frames") else mins
      out.append(
        f"| {k} | {light} | {b['segments']} | {_fmt(b['tl_fp_frames_per_1k@0.5'])} | "
        + f"{_per_hour(b['tl_fp_2frame_episodes_per_hour@0.5'], b.get('tl_fp_2frame_episodes@0.5'), lmins)} | "
        + f"{_per_hour(b['tl_fp_2frame_episodes_per_hour@0.6'], b.get('tl_fp_2frame_episodes@0.6'), lmins)} |"
      )

  out.append("\n## Events by lighting (approach hits at default threshold / n)\n")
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
