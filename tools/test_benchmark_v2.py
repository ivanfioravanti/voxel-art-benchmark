"""Tests for N-world catalog, configurable parallelism, benchmark modes, telemetry, sheet/film scaling, and blind judge."""

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import arena
import build as scene_build
import catalog
import film
import judge
import prepare_run
import sheet
import stats


class CatalogAndPrepareTests(unittest.TestCase):
    def test_catalog_tiers_and_defaults(self):
        cat = catalog.load_catalog()
        self.assertEqual(cat["default_worlds"], 24)
        self.assertEqual(cat["default_parallel"], 4)
        self.assertEqual(len(cat["worlds"]), 24)
        # Tier 1 must stay identical to the original 8 worlds
        t1 = [w["id"] for w in cat["worlds"][:8]]
        self.assertEqual(
            t1,
            [
                "medieval-castle",
                "mediterranean-harbor",
                "floating-sky-island",
                "pirate-cove",
                "jungle-temple",
                "treehouse-village",
                "cyberpunk-alley",
                "alpine-village",
            ],
        )

    def test_grid_layouts(self):
        self.assertEqual(catalog.grid_layout(4), (2, 2))
        self.assertEqual(catalog.grid_layout(8), (4, 2))
        self.assertEqual(catalog.grid_layout(12), (4, 3))
        self.assertEqual(catalog.grid_layout(16), (4, 4))
        self.assertEqual(catalog.grid_layout(24), (6, 4))
        self.assertEqual(catalog.grid_layout(32), (8, 4))

    def test_prepare_default_24_and_custom_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Default: all 24 worlds, 4 concurrent agents, scratch mode
            dest_def = prepare_run.prepare("test-24w-default", "TestModel", dest_root=tmp)
            cfg_def = json.loads((dest_def / "tools" / "run.json").read_text())
            self.assertEqual(cfg_def["world_count"], 24)
            self.assertEqual(cfg_def["parallel_agents"], 4)
            self.assertEqual(cfg_def["mode"], "scratch")
            self.assertEqual(len(cfg_def["worlds"]), 24)
            for wid in cfg_def["worlds"]:
                self.assertTrue((dest_def / wid / "prompt.md").is_file())
            self.assertFalse((dest_def / "src" / "engine.js").exists())

            # Fixed-engine 24-world run with 12 parallel agents + budget
            dest24 = prepare_run.prepare(
                "test-24w",
                "TestModel",
                hardware="4x DGX Spark",
                worlds_count=24,
                parallel=12,
                mode="fixed-engine",
                max_passes=4,
                dest_root=tmp,
            )
            cfg24 = json.loads((dest24 / "tools" / "run.json").read_text())
            self.assertEqual(cfg24["world_count"], 24)
            self.assertEqual(cfg24["parallel_agents"], 12)
            self.assertEqual(cfg24["mode"], "fixed-engine")
            self.assertEqual(cfg24["budget"]["max_passes"], 4)
            self.assertTrue((dest24 / "src" / "engine.js").is_file())
            self.assertTrue((dest24 / "docs" / "SCENE_GUIDE.md").is_file())
            # Tier 3 prompt materialized on demand
            self.assertTrue((dest24 / "bioluminescent-cavern" / "prompt.md").is_file())

            # Explicit selection
            dest_sel = prepare_run.prepare(
                "test-sel",
                "TestModel",
                select=["1", "venetian-canal", "16"],
                parallel=2,
                dest_root=tmp,
            )
            cfg_sel = json.loads((dest_sel / "tools" / "run.json").read_text())
            self.assertEqual(cfg_sel["worlds"], ["medieval-castle", "venetian-canal", "arctic-aurora-outpost"])
            self.assertEqual(cfg_sel["parallel_agents"], 2)


class TelemetrySheetFilmTests(unittest.TestCase):
    def test_concurrency_metrics_and_16_world_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = prepare_run.prepare(
                "sim-16",
                "SimModel 16x",
                hardware="4x DGX Spark",
                worlds_count=16,
                parallel=16,
                mode="fixed-engine",
                dest_root=root,
            )
            cfg = json.loads((dest / "tools" / "run.json").read_text())
            heroes = dest / ".captures" / "heroes"
            heroes.mkdir(parents=True)
            (dest / ".captures" / "run" / "verified").mkdir(parents=True)

            agents_tel = []
            for i, wid in enumerate(cfg["worlds"]):
                # Minimal HTML + dummy hero image + timing + verification
                (dest / wid / "index.html").write_text(f"<!doctype html><canvas></canvas><!-- {wid} -->")
                Image.new("RGB", (320, 180), ((i * 29) % 255, (i * 53 + 40) % 255, 140)).save(heroes / f"{wid}.png")
                (dest / ".captures" / "run" / "verified" / f"{wid}.json").write_text(
                    json.dumps(
                        {
                            "title": wid,
                            "rendered_voxels": 30000 + i * 1000,
                            "load_ms": 420,
                            "fps_median": 58.5,
                            "frame_ms_p95": 19.2,
                            "console_errors": 0,
                            "page_errors": 0,
                            "browser_errors": 0,
                            "checks": ["http", "nonblank", "fps"],
                        }
                    )
                )
                # Stagger finish times slightly (30-45 min) so straggler ratio = 1.5
                fin_min = 30 + (i % 16)
                agents_tel.append(
                    {
                        "scene": wid,
                        "calls": 20,
                        "output": 100000,
                        "input": 20000,
                        "cache": 1980000,
                        "step_sum": 1800.0,
                        "decode_sum": 1760.0,
                        "active_wall": fin_min * 60.0,
                        "started": "2026-12-17T10:00:00Z",
                        "finished": f"2026-12-17T10:{fin_min:02d}:00Z",
                        "iterations": 4,
                        "median_call_s": 18.5,
                        "max_call_s": 210.0,
                    }
                )
            (dest / ".captures" / "run" / "agent-telemetry.json").write_text(
                json.dumps({"agents": agents_tel}, indent=2)
            )

            compiled = stats.compile_stats(dest)
            tot = compiled["totals"]
            self.assertEqual(tot["scenes"], 16)
            self.assertEqual(tot["parallel_agents"], 16)
            self.assertGreater(tot["peak_parallel_tok_s"], tot["parallel_tok_s"])
            self.assertAlmostEqual(tot["cache_hit_ratio"], 0.99, places=2)
            self.assertEqual(tot["median_call_seconds"], 18.5)
            self.assertEqual(tot["max_call_seconds"], 210.0)
            self.assertGreater(tot["straggler_ratio"], 1.4)
            self.assertEqual(len(compiled["telemetry"]["concurrency_curve"]), 45)

            out_sheet = sheet.render_sheet(
                stats_path=dest / "benchmark-stats.json",
                heroes_dir=heroes,
                out_path=dest / "contact-sheet.png",
                width=1920,
            )
            im = Image.open(out_sheet)
            self.assertEqual(im.size[0], 1920)
            self.assertGreater(im.size[1], 1400)

    def test_reel_timing_scales_with_n(self):
        t8 = film.reel_timing(8)
        t16 = film.reel_timing(16)
        t24 = film.reel_timing(24)
        self.assertEqual(t8["seg_frames"], 90)
        self.assertAlmostEqual(t8["seg_seconds"], 3.0)
        self.assertEqual(t8["total_frames"], 840)
        self.assertAlmostEqual(t8["reel_seconds"], 28.0)
        self.assertAlmostEqual(t16["seg_seconds"], 3.0)
        self.assertAlmostEqual(t16["reel_seconds"], 52.0)
        self.assertAlmostEqual(t24["seg_seconds"], 3.0)
        self.assertAlmostEqual(t24["reel_seconds"], 76.0)


class BlindJudgeTests(unittest.TestCase):
    def test_manifest_and_ballot_scoring(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_a = root / "run-a"
            run_b = root / "run-b"
            for rdir, model in ((run_a, "Model Alpha"), (run_b, "Model Beta")):
                (rdir / "tools").mkdir(parents=True)
                (rdir / "tools" / "run.json").write_text(json.dumps({"run": rdir.name, "model": model}))
                for wid in ("medieval-castle", "cyberpunk-alley", "alpine-village"):
                    (rdir / wid).mkdir(parents=True)
                    (rdir / wid / "index.html").write_text("<canvas></canvas>")

            manifest = judge.create_manifest(run_a, run_b, seed=7)
            self.assertEqual(manifest["prompt_style"], "creative")
            self.assertEqual(len(manifest["pairs"]), 3)
            # Construct a ballot where run-a always wins regardless of flip
            votes = []
            for p in manifest["pairs"]:
                a_side = "left" if p["key"]["left"] == "run-a" else "right"
                b_side = "right" if a_side == "left" else "left"
                votes.append(
                    {
                        "pair_id": p["pair_id"],
                        "winner": a_side,
                        "scores": {
                            a_side: {"originality": 5, "composition": 4},
                            b_side: {"originality": 3, "composition": 3},
                        },
                    }
                )
            summary = judge.score_ballots(manifest, [{"votes": votes}])
            self.assertEqual(summary["total_votes"], 3)
            self.assertEqual(summary["runs"]["run-a"]["wins"], 3)
            self.assertEqual(summary["runs"]["run-a"]["win_rate"], 1.0)
            self.assertEqual(summary["runs"]["run-a"]["rubric_mean"]["originality"], 5.0)
            self.assertEqual(summary["runs"]["run-b"]["wins"], 0)


class ArenaMissionControlTests(unittest.TestCase):
    def test_stream_line_parser_and_command_builder(self):
        # JSON stream delta + usage
        text, usage, est = arena.parse_stream_line(
            json.dumps({"delta": {"text": "V.box(0,1,0,2,2,2,'#fff');"}, "usage": {"output_tokens": 120, "input_tokens": 40, "cache_read_tokens": 960}})
        )
        self.assertIn("V.box", text)
        self.assertEqual(usage, {"output": 120, "input": 40, "cache": 960})
        self.assertGreater(est, 0)

        # Plain stdout fallback
        text2, usage2, est2 = arena.parse_stream_line("Building medieval-castle terrain...")
        self.assertEqual(text2, "Building medieval-castle terrain...")
        self.assertIsNone(usage2)
        self.assertGreater(est2, 0)

        # Command builder supports pi/codex/claude/agy/gemini (and rejects unsupported backends cleanly)
        world = {"id": "medieval-castle", "title": "Medieval Castle"}
        cmd = arena.build_command("pi", "do work", world, "/tmp/run", model="m1")
        self.assertEqual(cmd, ["pi", "--mode", "json", "--model", "m1", "do work"])
        for unsupported in ("custom", "bogus-cli"):
            with self.assertRaises(ValueError):
                arena.build_command(unsupported, "do work", world, "/tmp/run", model="m1")

        # Pi with dedicated --provider, --model, and --thinking
        pi_cmd = arena.build_command("pi", "build castle", world, "/tmp/r", model="deepseek-v4.1-flash-1214", provider="dgx-spark", thinking="high")
        self.assertEqual(
            pi_cmd,
            ["pi", "--mode", "json", "--provider", "dgx-spark", "--model", "deepseek-v4.1-flash-1214", "--thinking", "high", "build castle"],
        )

        # detect_backends exposes all supported CLI backends + demo
        backends = arena.detect_backends()
        self.assertEqual(set(backends.keys()), {"pi", "codex", "claude", "agy", "gemini", "demo"})
        self.assertTrue(backends["demo"])

    def test_load_pi_models_json_redacts_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "models.json"
            mpath.write_text(
                json.dumps(
                    {
                        "providers": {
                            "dgx-spark": {
                                "name": "4x DGX Spark vLLM",
                                "baseUrl": "http://127.0.0.1:8000/v1",
                                "api": "openai-completions",
                                "apiKey": "sk-super-secret-do-not-leak",
                                "headers": {"Authorization": "Bearer secret"},
                                "models": [
                                    {"id": "deepseek-v4.1-flash-1214", "name": "DeepSeek v4.1 Flash", "reasoning": True, "contextWindow": 131072},
                                    {"id": "qwen4-35b-a3b"},
                                ],
                            },
                            "ollama": {
                                "baseUrl": "http://localhost:11434/v1",
                                "api": "openai-completions",
                                "models": [{"id": "qwen2.5-coder:32b"}],
                            },
                        }
                    }
                )
            )
            parsed = arena.load_pi_models(explicit_path=mpath)
            self.assertTrue(parsed["found"])
            self.assertEqual(len(parsed["providers"]), 2)
            self.assertEqual(parsed["providers"][0]["id"], "dgx-spark")
            self.assertEqual(len(parsed["providers"][0]["models"]), 2)
            self.assertEqual(parsed["providers"][0]["models"][0]["id"], "deepseek-v4.1-flash-1214")
            self.assertTrue(parsed["providers"][0]["models"][0]["reasoning"])
            serialized = json.dumps(parsed)
            self.assertNotIn("sk-super-secret", serialized)
            self.assertNotIn("Bearer secret", serialized)

    def test_pi_stream_accounting_no_double_count_or_tool_inflation(self):
        slot = arena.AgentSlot({"id": "medieval-castle", "index": "01", "title": "Medieval Castle"})
        slot.status = "coding"
        t0 = 1000.0
        slot.started_mono = t0

        # 1. User prompt message_end must contribute 0 output tokens
        ev = arena.parse_stream_event(json.dumps({"type": "message_end", "message": {"role": "user", "content": [{"type": "text", "text": "x" * 2000}]}}))
        slot.apply_stream_event(ev, t0 + 0.1)
        self.assertEqual(slot.output_tokens, 0)

        # 2. Assistant turn 1: message_start + 40 small message_update deltas (each carrying full accumulated message!) + message_end(output=120)
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "message_start", "message": {"role": "assistant"}})), t0 + 0.2)
        accum = ""
        for i in range(40):
            chunk = "abcd" * 3  # 12 chars (~3 tokens) per delta
            accum += chunk
            ev = arena.parse_stream_event(
                json.dumps(
                    {
                        "type": "message_update",
                        "assistantMessageEvent": {"type": "text_delta", "delta": chunk},
                        "message": {"role": "assistant", "content": [{"type": "text", "text": accum}], "usage": {"output": (i + 1) * 3}},
                    }
                )
            )
            slot.apply_stream_event(ev, t0 + 0.2 + i * 0.05)
        # During streaming: ~120 estimated tokens (NOT O(N^2)!)
        self.assertEqual(slot.output_tokens, 120)

        # Authoritative message_end reports exact 135 output tokens
        ev = arena.parse_stream_event(
            json.dumps(
                {
                    "type": "message_end",
                    "message": {
                        "id": "msg-1",
                        "role": "assistant",
                        "content": [{"type": "text", "text": accum}],
                        "usage": {"output": 135, "input": 500, "cacheRead": 9500},
                    },
                }
            )
        )
        slot.apply_stream_event(ev, t0 + 2.5)
        self.assertEqual(slot.output_tokens, 135)
        self.assertEqual(slot.calls, 1)

        # 3. Huge 20KB toolResult + duplicate turn_end/agent_end must NOT add any output tokens!
        for raw in (
            json.dumps({"type": "tool_execution_start", "toolName": "read", "args": {"path": "src/engine.js"}}),
            json.dumps({"type": "message_end", "message": {"role": "toolResult", "toolName": "read", "content": [{"type": "text", "text": "Z" * 20000}]}}),
            json.dumps({"type": "turn_end", "message": {"role": "assistant", "usage": {"output": 135, "input": 500, "cacheRead": 9500}}}),
        ):
            slot.apply_stream_event(arena.parse_stream_event(raw), t0 + 2.8)
        self.assertEqual(slot.output_tokens, 135)
        self.assertEqual(slot.calls, 1)

        # 4. Second assistant turn with 200 output tokens -> exact total = 335
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "message_start", "message": {"role": "assistant"}})), t0 + 3.0)
        slot.apply_stream_event(
            arena.parse_stream_event(
                json.dumps(
                    {
                        "type": "message_end",
                        "message": {"id": "msg-2", "role": "assistant", "usage": {"output": 200, "input": 100, "cacheRead": 10000}},
                    }
                )
            ),
            t0 + 4.5,
        )
        self.assertEqual(slot.output_tokens, 335)
        self.assertEqual(slot.calls, 2)
        rate = slot.live_tok_s(t0 + 4.5)
        # 335 tokens over 4.5s window -> ~74.4 tok/s (bounded, no 10x spike)
        self.assertGreater(rate, 50.0)
        self.assertLess(rate, 110.0)

    def test_pure_model_time_excludes_tool_execution_and_supports_1_or_2_agents(self):
        slot = arena.AgentSlot({"id": "cyberpunk-alley", "index": "07", "title": "Cyberpunk Alley"})
        slot.status = "coding"
        t0 = 2000.0
        slot.started_mono = t0

        # Turn 1: message_start at t0, first delta at t0+0.5s (TTFT=0.5s), message_end at t0+2.5s (2.5s model time, 2.0s decode)
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "message_start", "message": {"role": "assistant"}})), t0)
        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "hello world"}})),
            t0 + 0.5,
        )
        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_end", "message": {"id": "m1", "role": "assistant", "usage": {"output": 100, "input": 50, "cacheRead": 950}}})),
            t0 + 2.5,
        )

        # 10-second tool execution gap (preview.py + verify.py) -> must NOT count toward model_call_seconds!
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "tool_execution_start", "toolName": "bash", "args": {"command": "python3 tools/verify.py cyberpunk-alley"}})), t0 + 2.6)
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "message_end", "message": {"role": "toolResult", "toolName": "bash"}})), t0 + 12.6)

        # Turn 2: message_start at t0+13.0, message_end at t0+15.5 (2.5s model time)
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "message_start", "message": {"role": "assistant"}})), t0 + 13.0)
        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_end", "message": {"id": "m2", "role": "assistant", "usage": {"output": 150, "input": 50, "cacheRead": 1000}}})),
            t0 + 15.5,
        )
        slot.finished_mono = t0 + 15.5
        slot.status = "done"

        d = slot.to_dict(now_mono=t0 + 15.5)
        self.assertAlmostEqual(d["elapsed_s"], 15.5, places=1)
        self.assertAlmostEqual(d["model_call_s"], 5.0, places=1)
        self.assertAlmostEqual(d["decode_s"], 4.5, places=1)
        # 250 tokens / 5.0s pure model time = 50.0 tok/s (not diluted to 250 / 15.5 = 16.1!)
        self.assertAlmostEqual(d["model_tok_s"], 50.0, places=1)

        # 1-agent and 2-agent launches work cleanly (including explicit world picks)
        mgr = arena.ArenaManager()
        s1 = mgr.start_run({"count": 1, "backend": "demo"})
        self.assertEqual(s1["world_count"], 1)
        mgr.stop_all()

        s2 = mgr.start_run({"count": 2, "backend": "demo", "worlds": "7,14"})
        self.assertEqual(s2["world_count"], 2)
        self.assertEqual([a["id"] for a in s2["agents"]], ["cyberpunk-alley", "grand-pier-carnival"])
        mgr.stop_all()

    def test_reconcile_window_never_spikes_on_unstreamed_reasoning_turn(self):
        slot = arena.AgentSlot({"id": "medieval-castle", "index": "01", "title": "Medieval Castle"})
        slot.status = "coding"
        t0 = 5000.0
        slot.started_mono = t0

        # 300-second turn with 6,000 total output tokens (true rate = 20.0 tok/s),
        # where only 1 token of visible text ("Done") streamed at the end
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "message_start", "message": {"role": "assistant"}})), t0)
        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "Done"}})),
            t0 + 299.0,
        )
        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_end", "message": {"id": "big-1", "role": "assistant", "usage": {"output": 6000, "input": 100, "cacheRead": 9900}}})),
            t0 + 300.0,
        )
        rate = slot.live_tok_s(t0 + 300.0)
        # Must reflect true ~20.0 tok/s rate, NOT 6000 / 5s = 1200 tok/s!
        self.assertAlmostEqual(rate, 20.0, delta=0.5)
        self.assertEqual(slot.output_tokens, 6000)

    def test_reconcile_bursty_tail_adaptive_cpt_and_peak_median_filter(self):
        # 1. Bursty tail before message_end with JS-like 2 chars/tok must NOT amplify by 2x
        slot = arena.AgentSlot({"id": "alpine-village", "index": "08", "title": "Alpine Village"})
        slot.status = "coding"
        t0 = 8000.0
        slot.started_mono = t0
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "message_start", "message": {"role": "assistant"}})), t0)
        # Slow trickle for first 195s (3800 chars) then bursty 3400 chars in final 5s -> 7200 chars total
        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "x" * 3800}})),
            t0 + 50.0,
        )
        for i in range(5):
            slot.apply_stream_event(
                arena.parse_stream_event(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "y" * 680}})),
                t0 + 195.5 + i,
            )
        # Authoritative turn output = 3600 tokens over 200s -> true average = 18.0 tok/s (2.0 chars/tok)
        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_end", "message": {"id": "burst-1", "role": "assistant", "usage": {"output": 3600, "input": 100, "cacheRead": 5000}}})),
            t0 + 200.0,
        )
        rate = slot.live_tok_s(t0 + 200.0)
        self.assertAlmostEqual(rate, 18.0, delta=0.5)
        # Adaptive chars_per_token must move downward from 4.0 toward 2.0
        self.assertLess(slot.chars_per_token, 3.5)

        # 2. Non-JSON stderr noise must NOT add tokens when json_only=True
        ev_err = arena.parse_stream_event("Warning: experimental fetch API " + ("!" * 400), json_only=True)
        self.assertEqual(ev_err["kind"], "log")
        self.assertEqual(ev_err["delta_chars"], 0)

        # 3. Single-tick spike on real backend must NOT latch peak_tok_s (median of 5 samples)
        mgr = arena.ArenaManager()
        mgr.backend = "pi"
        mgr.running = True
        mgr.started_mono = 0.0  # well past PEAK_WARMUP_S
        mgr.slots = [slot]
        # Simulate 4 normal ticks (~18 tok/s) and 1 artificial 900 tok/s glitch in agg_samples
        mgr.agg_samples.extend([18.0, 19.0, 900.0, 18.5])
        slot.status = "coding"
        slot.started_mono = 0.0
        snap = mgr.aggregate_snapshot(include_logs=False)
        self.assertLess(snap["peak_tok_s"], 50.0)

    def test_postproc_plan_includes_sheet_and_mp4_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = prepare_run.prepare(
                "pp-test-4w",
                "TestModel",
                worlds_count=4,
                parallel=4,
                mode="fixed-engine",
                dest_root=tmp,
            )
            mgr = arena.ArenaManager()
            plan = mgr._build_postproc_plan(dest, include_film=True, film_jobs=8)
            names = [name for name, _, _ in plan]
            self.assertEqual(names, ["build", "verify", "capture", "stats", "sheet", "film", "gallery", "index"])
            film_cmd = dict((n, c) for n, c, _ in plan)["film"]
            self.assertIn("--reel", film_cmd)
            self.assertEqual(film_cmd[film_cmd.index("--jobs") + 1], "2")
            plan_def = mgr._build_postproc_plan(dest, include_film=True)
            film_cmd_def = dict((n, c) for n, c, _ in plan_def)["film"]
            self.assertEqual(film_cmd_def[film_cmd_def.index("--jobs") + 1], "2")

            # Scratch mode must ALSO include capture, sheet, and film (no src/frame.html required)
            dest_scratch = prepare_run.prepare(
                "pp-test-scratch-2w",
                "TestModel",
                worlds_count=2,
                parallel=2,
                mode="scratch",
                dest_root=tmp,
            )
            self.assertTrue((dest_scratch / "tools" / "capture.py").is_file())
            plan_scratch = mgr._build_postproc_plan(dest_scratch, include_film=True, film_jobs=2)
            names_scratch = [name for name, _, _ in plan_scratch]
            self.assertEqual(names_scratch, ["verify", "capture", "stats", "sheet", "film", "gallery", "index"])

    def test_stop_all_escalates_to_sigkill_on_stubborn_process(self):
        import subprocess
        import sys
        import time

        mgr = arena.ArenaManager()
        slot = arena.AgentSlot({"id": "medieval-castle", "index": "01", "title": "Medieval Castle"})
        slot.status = "coding"
        # Spawn a child that explicitly ignores SIGTERM to prove SIGKILL escalation works
        proc = subprocess.Popen(
            [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"],
            start_new_session=True,
        )
        slot.proc = proc
        mgr.slots = [slot]
        mgr.slots_by_id = {slot.id: slot}
        mgr.running = True
        time.sleep(0.15)
        mgr.stop_all(grace_s=0.3)
        self.assertIsNotNone(proc.poll(), "Stubborn process should be killed via SIGKILL")
        self.assertEqual(slot.status, "stopped")

    def test_arena_max_24_and_live_demo_aggregation(self):
        mgr = arena.ArenaManager()
        self.assertEqual(arena.MAX_AGENTS, 24)
        self.assertEqual(len(mgr.catalog_worlds()), 24)
        with self.assertRaises(ValueError):
            mgr.start_run({"count": 25, "backend": "demo"})
        with self.assertRaises(ValueError):
            mgr.start_run({"count": 0, "backend": "demo"})

        # Verify 24-agent launch works cleanly across all 24 catalog worlds (defaulting to 4 concurrent)
        mgr.start_run({"count": 24, "backend": "demo", "mode": "fixed-engine", "model": "TestCluster24"})
        snap24 = mgr.aggregate_snapshot(include_logs=False)
        mgr.stop_all()
        self.assertEqual(snap24["world_count"], 24)
        self.assertEqual(snap24["parallel_agents"], 4)
        self.assertEqual(snap24["agents"][-1]["id"], "bioluminescent-cavern")

        # Start 6 parallel demo agents and verify live aggregated tok/s > 0
        import time

        mgr.start_run({"count": 6, "parallel": 6, "backend": "demo", "mode": "fixed-engine", "model": "TestCluster"})
        time.sleep(0.9)
        snap = mgr.aggregate_snapshot(include_logs=True)
        mgr.stop_all()
        self.assertEqual(snap["world_count"], 6)
        self.assertGreater(snap["total_output_tokens"], 0)
        self.assertGreater(snap["agg_tok_s"], 0.0)
        self.assertGreater(snap["peak_tok_s"], 0.0)
        self.assertTrue(all(len(a["logs"]) > 0 for a in snap["agents"]))
        mgr.clear_logs()
        snap_cleared = mgr.aggregate_snapshot(include_logs=True)
        self.assertTrue(all(len(a["logs"]) == 0 for a in snap_cleared["agents"]))

    def test_stop_all_and_stop_last_agent_freeze_mean_rate_and_elapsed(self):
        import time

        mgr = arena.ArenaManager()
        mgr.start_run({"count": 2, "backend": "demo"})
        time.sleep(0.8)
        mgr.stop_all()

        snap1 = mgr.aggregate_snapshot(include_logs=False)
        self.assertFalse(snap1["running"])
        self.assertEqual(snap1["agg_tok_s"], 0.0)
        self.assertGreater(snap1["elapsed_s"], 0.5)
        self.assertGreater(snap1["mean_tok_s"], 0.0)

        time.sleep(0.6)
        snap2 = mgr.aggregate_snapshot(include_logs=False)
        self.assertEqual(snap2["elapsed_s"], snap1["elapsed_s"])
        self.assertEqual(snap2["mean_tok_s"], snap1["mean_tok_s"])
        self.assertEqual(snap2["total_output_tokens"], snap1["total_output_tokens"])

        # Stopping the last remaining single agent must also freeze elapsed_s and mean_tok_s
        mgr.start_run({"count": 1, "backend": "demo"})
        wid = mgr.slots[0].id
        time.sleep(0.8)
        mgr.stop_all(world_id=wid)

        single1 = mgr.aggregate_snapshot(include_logs=False)
        self.assertFalse(single1["running"])
        self.assertGreater(single1["mean_tok_s"], 0.0)

        time.sleep(0.6)
        single2 = mgr.aggregate_snapshot(include_logs=False)
        self.assertEqual(single2["elapsed_s"], single1["elapsed_s"])
        self.assertEqual(single2["mean_tok_s"], single1["mean_tok_s"])


class CreativePromptStyleTests(unittest.TestCase):
    def test_all_24_worlds_have_creative_prompts(self):
        cat = catalog.load_catalog()
        self.assertEqual(len(cat["worlds"]), 24)
        for w in cat["worlds"]:
            std = catalog.world_prompt(w, "standard")
            cre = catalog.world_prompt(w, "creative")
            self.assertTrue(std, f"{w['id']} missing standard prompt")
            self.assertTrue(cre, f"{w['id']} missing creative prompt")
            self.assertNotEqual(std, cre, f"{w['id']} creative prompt must differ from standard")
            self.assertIn("single HTML file", cre)
            self.assertIn("Choose your own", cre)
            self.assertIn("flickering", std.lower())
            self.assertIn("flickering", cre.lower())
            self.assertIn("model name and effort level", std.lower())
            self.assertIn("model name and effort level", cre.lower())
            md = catalog.prompt_markdown(w, "creative")
            self.assertIn("(Creative)", md)
            self.assertIn(cre, md)
            root_md = catalog.ROOT / w["id"] / "prompt.md"
            if root_md.is_file():
                self.assertEqual(root_md.read_text(encoding="utf-8"), md)
        with self.assertRaises(ValueError):
            catalog.world_prompt(cat["worlds"][0], "bogus")

    def test_prepare_creative_default_and_standard_override(self):
        self.assertEqual(catalog.DEFAULT_PROMPT_STYLE, "creative")
        cat_by_id = {w["id"]: w for w in catalog.load_catalog()["worlds"]}
        with tempfile.TemporaryDirectory() as tmp:
            # Default prepare() uses creative prompt style
            dest = prepare_run.prepare(
                "creative-default-run",
                "CreativeModel",
                worlds_count=24,
                parallel=16,
                mode="fixed-engine",
                dest_root=tmp,
            )
            cfg = json.loads((dest / "tools" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["prompt_style"], "creative")
            self.assertEqual(cfg["mode"], "fixed-engine")
            start_md = (dest / "START.md").read_text(encoding="utf-8")
            self.assertIn("`creative`", start_md)

            for wid in ("medieval-castle", "alpine-village", "venetian-canal", "bioluminescent-cavern"):
                txt = (dest / wid / "prompt.md").read_text(encoding="utf-8")
                self.assertIn(cat_by_id[wid]["prompt_creative"], txt)
                self.assertNotIn(cat_by_id[wid]["prompt"], txt)

            # Explicit prompt_style="standard" writes canonical standard prompts (not root creative prompt.md)
            std_dest = prepare_run.prepare(
                "standard-override-run",
                "StandardModel",
                worlds_count=4,
                parallel=4,
                mode="scratch",
                prompt_style="standard",
                dest_root=tmp,
            )
            std_cfg = json.loads((std_dest / "tools" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(std_cfg["prompt_style"], "standard")
            for wid in ("medieval-castle", "mediterranean-harbor"):
                txt = (std_dest / wid / "prompt.md").read_text(encoding="utf-8")
                self.assertIn(cat_by_id[wid]["prompt"], txt)
                self.assertNotIn(cat_by_id[wid]["prompt_creative"], txt)

            with self.assertRaises(ValueError):
                prepare_run.prepare("bad-style", "M", prompt_style="invalid", dest_root=tmp)

    def test_judge_and_stats_and_sheet_and_arena_support_creative(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_a = prepare_run.prepare(
                "cre-a",
                "Model A",
                worlds_count=2,
                parallel=2,
                mode="scratch",
                prompt_style="creative",
                dest_root=root,
            )
            run_b = prepare_run.prepare(
                "cre-b",
                "Model B",
                worlds_count=2,
                parallel=2,
                mode="scratch",
                prompt_style="creative",
                dest_root=root,
            )
            for run_dir in (run_a, run_b):
                heroes = run_dir / ".captures" / "heroes"
                heroes.mkdir(parents=True)
                for wid in ("medieval-castle", "mediterranean-harbor"):
                    (run_dir / wid / "index.html").write_text("<!doctype html><canvas></canvas>")
                    Image.new("RGB", (320, 180), (40, 80, 120)).save(heroes / f"{wid}.png")

            st = stats.compile_stats(run_a)
            self.assertEqual(st["prompt_style"], "creative")
            self.assertIn("prompts=creative", st["methodology"]["duration"])

            sheet_out = sheet.render_sheet(
                stats_path=run_a / "benchmark-stats.json",
                heroes_dir=run_a / ".captures" / "heroes",
                out_path=run_a / "contact-sheet.png",
                width=1920,
            )
            self.assertTrue(sheet_out.is_file())

            manifest = judge.create_manifest(run_a, run_b, seed=7)
            self.assertEqual(manifest["prompt_style"], "creative")
            rubric_ids = [r["id"] for r in manifest["rubric"]]
            self.assertIn("originality", rubric_ids)
            self.assertNotIn("prompt_fidelity", rubric_ids)
            cat_by_id = {w["id"]: w for w in catalog.load_catalog()["worlds"]}
            for pair in manifest["pairs"]:
                self.assertEqual(pair["prompt"], cat_by_id[pair["world_id"]]["prompt_creative"])

            mgr = arena.ArenaManager()
            with self.assertRaises(ValueError):
                mgr.start_run({"count": 2, "backend": "demo", "prompt_style": "unknown"})
            mgr.start_run({"count": 2, "backend": "demo", "mode": "scratch", "prompt_style": "creative"})
            snap = mgr.aggregate_snapshot(include_logs=False)
            mgr.stop_all()
            self.assertEqual(snap["prompt_style"], "creative")
            wp = arena.build_worker_prompt(cat_by_id["alpine-village"], "scratch", prompt_style="creative")
            self.assertIn("Creative prompt mode", wp)
            self.assertIn("flickering", wp.lower())
            self.assertIn("model name", wp.lower())
            self.assertIn("effort level", wp.lower())

            wp_named = arena.build_worker_prompt(
                cat_by_id["alpine-village"],
                "scratch",
                prompt_style="creative",
                model="Gemini 4 Pro",
                effort="high",
            )
            self.assertIn("Gemini 4 Pro", wp_named)
            self.assertIn("high", wp_named)

            wp_fixed = arena.build_worker_prompt(
                cat_by_id["alpine-village"],
                "fixed-engine",
                prompt_style="creative",
                model="DeepSeek v4.1 Flash",
                effort="medium",
            )
            self.assertIn("DeepSeek v4.1 Flash", wp_fixed)
            self.assertIn("medium", wp_fixed)
            self.assertIn("src/frame.html", wp_fixed)

    def test_model_and_effort_badge_in_build_and_prepare(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = prepare_run.prepare(
                "badge-test",
                "Gemini 4 Pro",
                worlds_count=1,
                parallel=1,
                mode="fixed-engine",
                sampling={"thinking": "medium"},
                dest_root=tmp,
            )
            cfg = json.loads((dest / "tools" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["sampling"]["thinking"], "medium")
            self.assertEqual(cfg["sampling"]["effort"], "medium")

            start_md = (dest / "START.md").read_text(encoding="utf-8")
            self.assertIn("Gemini 4 Pro", start_md)
            self.assertIn("medium", start_md)

            (dest / "src" / "medieval-castle.js").write_text("/*TEST_CASTLE*/", encoding="utf-8")
            orig_root = scene_build.root
            try:
                scene_build.root = dest
                built = scene_build.build(only={"medieval-castle"}, quiet=True)
            finally:
                scene_build.root = orig_root
            self.assertEqual(built, ["medieval-castle"])
            html = (dest / "medieval-castle" / "index.html").read_text(encoding="utf-8")
            self.assertIn("Gemini 4 Pro", html)
            self.assertIn("effort: <b>medium</b>", html)
            self.assertNotIn("%%MODEL_BADGE%%", html)

    def test_pi_model_sampling_defaults_autoselect_and_persist(self):
        ds = catalog.resolve_model_defaults("deepseek-v4.1-flash-1214")
        self.assertEqual(ds["id"], "deepseek-v4")
        self.assertEqual(ds["temperature"], 1.0)
        self.assertEqual(ds["top_p"], 0.95)
        self.assertEqual(ds["thinking"], "high")

        qw = catalog.resolve_model_defaults("Qwen4-Coder")
        self.assertEqual(qw["id"], "qwen")
        self.assertEqual(qw["temperature"], 0.6)
        self.assertEqual(qw["top_p"], 0.95)
        self.assertEqual(qw["top_k"], 20)

        mg = catalog.resolve_model_defaults("Muse-Glimmer-1.5-30B-NVFP4")
        self.assertEqual(mg["id"], "muse-glimmer")
        self.assertEqual(mg["thinking"], "xhigh")
        self.assertEqual(mg["effort"], "xhigh")

        fb = catalog.resolve_model_defaults("some-custom-local-llm")
        self.assertGreater(fb["temperature"], 0.0)
        self.assertEqual(fb["top_p"], 0.95)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Pi models.json attaches resolved defaults + honors explicit overrides
            models_path = root / "models.json"
            models_path.write_text(
                json.dumps(
                    {
                        "providers": {
                            "spark": {
                                "models": [
                                    {"id": "deepseek-v4.1-flash-1214", "name": "DeepSeek v4.1 Flash", "reasoning": True},
                                    {"id": "custom-tuned", "temperature": 0.85, "top_p": 0.92, "thinking": "medium"},
                                ]
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            loaded = arena.load_pi_models(root=root, explicit_path=models_path)
            models = {m["id"]: m for m in loaded["providers"][0]["models"]}
            self.assertEqual(models["deepseek-v4.1-flash-1214"]["defaults"]["temperature"], 1.0)
            self.assertEqual(models["deepseek-v4.1-flash-1214"]["defaults"]["top_p"], 0.95)
            self.assertEqual(models["deepseek-v4.1-flash-1214"]["defaults"]["thinking"], "high")
            self.assertEqual(models["custom-tuned"]["defaults"]["temperature"], 0.85)
            self.assertEqual(models["custom-tuned"]["defaults"]["top_p"], 0.92)
            self.assertEqual(models["custom-tuned"]["defaults"]["thinking"], "medium")

            # prepare_run + stats persist auto-resolved sampling defaults
            dest = prepare_run.prepare(
                "ds-defaults",
                "DeepSeek v4.1 Flash",
                worlds_count=1,
                parallel=1,
                dest_root=root,
            )
            cfg = json.loads((dest / "tools" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["sampling"]["preset"], "deepseek-v4")
            self.assertEqual(cfg["sampling"]["temperature"], 1.0)
            self.assertEqual(cfg["sampling"]["top_p"], 0.95)
            self.assertEqual(cfg["sampling"]["thinking"], "high")
            (dest / "medieval-castle" / "index.html").write_text("<!doctype html><canvas></canvas>")
            st = stats.compile_stats(dest)
            self.assertEqual(st["sampling"]["temperature"], 1.0)

            # ArenaManager validates sampling & exposes it in state snapshot
            mgr = arena.ArenaManager()
            with self.assertRaises(ValueError):
                mgr.start_run({"count": 1, "backend": "demo", "temperature": 3.5})
            mgr.start_run({"count": 1, "backend": "demo", "model": "deepseek-v4.1-flash-1214"})
            snap = mgr.aggregate_snapshot(include_logs=False)
            mgr.stop_all()
            self.assertEqual(snap["sampling"]["preset"], "deepseek-v4")
            self.assertEqual(snap["sampling"]["temperature"], 1.0)
            self.assertEqual(snap["sampling"]["top_p"], 0.95)


class MultiSessionArenaTests(unittest.TestCase):
    def test_arena_hub_concurrent_sessions_isolation_and_lifecycle(self):
        import time

        hub = arena.ArenaHub()
        try:
            init_list = hub.list_sessions()
            self.assertEqual(len(init_list["sessions"]), 1)
            s1_id = init_list["sessions"][0]["session_id"]

            s2 = hub.create_session(name="Qwen Run")
            s2_id = s2["session_id"]
            self.assertNotEqual(s1_id, s2_id)
            self.assertEqual(s2["session_name"], "Qwen Run")

            # Launch two different models concurrently in separate sessions
            snap1 = hub.start_run({"count": 2, "backend": "demo", "model": "DeepSeek v4.1 Flash"}, session_id=s1_id)
            snap2 = hub.start_run({"count": 3, "backend": "demo", "model": "Qwen4-Coder"}, session_id=s2_id)
            self.assertEqual(snap1["session_id"], s1_id)
            self.assertEqual(snap2["session_id"], s2_id)

            time.sleep(0.8)
            listing = hub.list_sessions()
            self.assertEqual(listing["totals"]["total_sessions"], 2)
            self.assertEqual(listing["totals"]["running_sessions"], 2)
            self.assertEqual(listing["totals"]["total_agents"], 5)
            self.assertGreater(listing["totals"]["total_agg_tok_s"], 0.0)
            self.assertGreater(listing["totals"]["total_output_tokens"], 0)

            # Stopping session 1 must NOT stop session 2
            hub.get_session(s1_id).stop_all()
            self.assertFalse(hub.aggregate_snapshot(session_id=s1_id)["running"])
            self.assertTrue(hub.aggregate_snapshot(session_id=s2_id)["running"])

            # Rename session 2
            renamed = hub.rename_session(s2_id, "Qwen4 Benchmark")
            by_id = {s["session_id"]: s for s in renamed["sessions"]}
            self.assertEqual(by_id[s2_id]["session_name"], "Qwen4 Benchmark")

            # Stop all sessions
            hub.stop_all_sessions()
            self.assertEqual(hub.list_sessions()["totals"]["running_sessions"], 0)

            # Delete session 2, then verify deleting last remaining session is rejected
            after_del = hub.delete_session(s2_id)
            self.assertEqual(len(after_del["sessions"]), 1)
            with self.assertRaises(ValueError):
                hub.delete_session(s1_id)
        finally:
            hub.close_all()

    def test_arena_http_multi_session_api_and_scoped_previews(self):
        import io
        import time

        pi_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(pi_tmp.cleanup)
        mpath = Path(pi_tmp.name) / "models.json"
        mpath.write_text(json.dumps({"providers": {}}), encoding="utf-8")
        hub = arena.ArenaHub(pi_models_path=mpath)
        handler_cls = arena.make_handler(hub)

        class FakeSocket:
            def __init__(self, raw_req: bytes):
                self._rfile = io.BytesIO(raw_req)
                self._wfile = io.BytesIO()

            def makefile(self, mode, *args, **kwargs):
                return self._rfile if "r" in mode else self._wfile

            def sendall(self, data):
                self._wfile.write(data)

        def req_json(method, path, payload=None):
            body = json.dumps(payload).encode("utf-8") if payload is not None else b""
            headers = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1"]
            if body:
                headers.append("Content-Type: application/json")
                headers.append(f"Content-Length: {len(body)}")
            raw = ("\r\n".join(headers) + "\r\n\r\n").encode("utf-8") + body
            sock = FakeSocket(raw)
            handler_cls(sock, ("127.0.0.1", 0), None)
            resp = sock._wfile.getvalue()
            head, _, resp_body = resp.partition(b"\r\n\r\n")
            status_line = head.split(b"\r\n", 1)[0].decode("utf-8")
            status_code = int(status_line.split(" ", 2)[1])
            parsed = json.loads(resp_body.decode("utf-8")) if resp_body.startswith(b"{") else resp_body.decode("utf-8")
            return status_code, parsed

        try:
            # Initial config includes sessions metadata
            status, cfg = req_json("GET", "/api/config")
            self.assertEqual(status, 200)
            self.assertEqual(len(cfg["sessions"]["sessions"]), 1)
            s1_id = cfg["active_session_id"]

            # Create session 2 via POST /api/sessions
            status, created = req_json("POST", "/api/sessions", {"name": "Model B"})
            self.assertEqual(status, 200)
            s2_id = created["session"]["session_id"]
            self.assertEqual(len(created["sessions"]["sessions"]), 2)

            # Start distinct models in session 1 and session 2
            st_code1, st1 = req_json("POST", "/api/start", {"session_id": s1_id, "count": 2, "backend": "demo", "model": "Model Alpha"})
            st_code2, st2 = req_json("POST", "/api/start", {"session_id": s2_id, "count": 3, "backend": "demo", "model": "Model Beta"})
            self.assertEqual(st_code1, 200)
            self.assertEqual(st_code2, 200)
            self.assertEqual(st1["model"], "Model Alpha")
            self.assertEqual(st2["model"], "Model Beta")
            self.assertEqual(st1["world_count"], 2)
            self.assertEqual(st2["world_count"], 3)

            time.sleep(0.5)
            _, sess_list = req_json("GET", "/api/sessions")
            self.assertEqual(sess_list["totals"]["running_sessions"], 2)

            # State queries are scoped to the requested session_id
            _, q1 = req_json("GET", f"/api/state?session_id={s1_id}")
            _, q2 = req_json("GET", f"/api/state?session_id={s2_id}")
            self.assertEqual(q1["model"], "Model Alpha")
            self.assertEqual(q2["model"], "Model Beta")

            # Preview routes /preview/s/<session_id>/... serve each session's own run_dir
            with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
                Path(d1, "marker.json").write_text(json.dumps({"owner": "alpha"}), encoding="utf-8")
                Path(d2, "marker.json").write_text(json.dumps({"owner": "beta"}), encoding="utf-8")
                hub.get_session(s1_id).run_dir = Path(d1)
                hub.get_session(s2_id).run_dir = Path(d2)
                code1, p1 = req_json("GET", f"/preview/s/{s1_id}/marker.json")
                code2, p2 = req_json("GET", f"/preview/s/{s2_id}/marker.json")
                self.assertEqual(code1, 200)
                self.assertEqual(code2, 200)
                self.assertEqual(p1["owner"], "alpha")
                self.assertEqual(p2["owner"], "beta")

            # Stop session 1 only -> session 2 keeps running
            _, stopped1 = req_json("POST", "/api/stop", {"session_id": s1_id})
            self.assertFalse(stopped1["running"])
            _, check2 = req_json("GET", f"/api/state?session_id={s2_id}")
            self.assertTrue(check2["running"])

            # Rename session 2
            _, ren = req_json("POST", "/api/sessions/rename", {"session_id": s2_id, "name": "Beta Renamed"})
            names = {s["session_id"]: s["session_name"] for s in ren["sessions"]["sessions"]}
            self.assertEqual(names[s2_id], "Beta Renamed")

            # Delete session 2 (stops it cleanly), then verify deleting last remaining returns 400
            del_code, deleted = req_json("DELETE", f"/api/sessions/{s2_id}")
            self.assertEqual(del_code, 200)
            self.assertTrue(deleted["ok"])
            self.assertEqual(len(deleted["sessions"]["sessions"]), 1)

            bad_code, bad_body = req_json("DELETE", f"/api/sessions/{s1_id}")
            self.assertEqual(bad_code, 400)
            self.assertIn("error", bad_body)
        finally:
            hub.close_all()

    def test_postproc_error_never_deadlocks_session_or_hub(self):
        import sys
        import threading

        hub = arena.ArenaHub()
        try:
            s2 = hub.create_session(name="Failing Postproc")
            sess2 = hub.get_session(s2["session_id"])
            with tempfile.TemporaryDirectory() as tmp:
                run_dir = Path(tmp)
                sess2.run_dir = run_dir
                sess2.backend = "pi"
                sess2.postproc = {
                    "status": "running",
                    "step": "build",
                    "step_index": 0,
                    "step_total": 1,
                    "steps": [{"name": "build", "status": "pending", "elapsed_s": 0.0}],
                    "log": "",
                    "error": "",
                    "artifacts": sess2._scan_artifacts(run_dir),
                }
                plan = [("build", [sys.executable, "-c", "import sys; print('boom'); sys.exit(2)"], run_dir)]
                t = threading.Thread(target=sess2._run_postproc, args=(run_dir, plan), daemon=True)
                t.start()
                t.join(timeout=5.0)
                self.assertFalse(t.is_alive(), "_run_postproc deadlocked on failing step")
                self.assertEqual(sess2.postproc["status"], "error")
                self.assertIn("boom", sess2.postproc["error"])
                # Hub and both sessions must remain completely responsive
                listing = hub.list_sessions()
                self.assertEqual(len(listing["sessions"]), 2)
        finally:
            hub.close_all()


    def test_buffered_toolcall_flush_never_spikes_live_or_peak_tok_s(self):
        # Reproduce a 1200s turn where the provider buffers a 62 KB write tool call
        # and flushes all toolcall_delta chunks in <1s right before message_end.
        slot = arena.AgentSlot({"id": "grand-pier-carnival", "index": "14", "title": "Grand Pier Carnival"})
        slot.status = "coding"
        slot.chars_per_token = 2.6
        t0 = 10000.0
        slot.started_mono = t0

        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_start", "message": {"role": "assistant"}})),
            t0,
        )
        # Steady thinking stream over first 600s (~13,000 chars = ~5,000 est tokens)
        slot.apply_stream_event(
            arena.parse_stream_event(
                json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "thinking_delta", "delta": "a" * 13000}})
            ),
            t0 + 600.0,
        )
        # Server buffers 62,400-char write toolcall for 600s, then flushes in 0.4s
        for i in range(4):
            slot.apply_stream_event(
                arena.parse_stream_event(
                    json.dumps(
                        {"type": "message_update", "assistantMessageEvent": {"type": "toolcall_delta", "delta": "x" * 15600}}
                    )
                ),
                t0 + 1199.5 + i * 0.1,
            )

        # In-flight rate BEFORE message_end must stay bounded to the turn average (~24 tok/s),
        # NOT 24,000 / 15s = 1,600 tok/s!
        rate_mid_flush = slot.live_tok_s(t0 + 1199.9)
        self.assertLess(rate_mid_flush, 40.0)
        self.assertGreater(rate_mid_flush, 15.0)

        # Rapid sub-second aggregate_snapshot polling must sample at most once per PEAK_SAMPLE_INTERVAL_S
        mgr = arena.ArenaManager()
        try:
            mgr.backend = "pi"
            mgr.running = True
            mgr.started_mono = 0.0
            mgr.slots = [slot]
            mgr._last_peak_sample_mono = 0.0
            for _ in range(10):
                mgr.aggregate_snapshot(include_logs=False)
            self.assertLessEqual(len(mgr.agg_samples), 1)
        finally:
            mgr.close()

    def test_pi_stream_error_and_missing_deliverable_mark_slot_error(self):
        import sys
        from unittest import mock

        # 1. Pi exits 0 after message_end stopReason="error" (stream stall watchdog) -> must be status="error"
        stall_msg = "model owner made no progress for 300s; request aborted by the stream stall watchdog"
        stall_script = (
            "import json; "
            f"print(json.dumps({{'type': 'message_start', 'message': {{'role': 'assistant'}}}})); "
            f"print(json.dumps({{'type': 'message_end', 'message': {{'role': 'assistant', 'stopReason': 'error', 'errorMessage': {stall_msg!r}, 'usage': {{'output': 0, 'input': 0, 'cacheRead': 0}}}}}}))"
        )
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "src").mkdir()
            # Even if src/<world>.js was written earlier, terminal stream error must mark slot error
            (run_dir / "src" / "arctic-aurora-outpost.js").write_text("// partial\n", encoding="utf-8")

            mgr = arena.ArenaManager(root=run_dir)
            try:
                mgr.backend = "pi"
                mgr.mode = "fixed-engine"
                mgr.run_dir = run_dir
                mgr.max_retries = 0
                slot = arena.AgentSlot({"id": "arctic-aurora-outpost", "index": "16", "title": "Arctic Aurora Outpost"})
                slot.status = "coding"
                slot.started_mono = 1.0
                mgr.slots = [slot]
                mgr.slots_by_id = {slot.id: slot}
                with mock.patch.object(arena, "build_command", return_value=[sys.executable, "-c", stall_script]):
                    mgr._run_subprocess_slot(slot)
                self.assertEqual(slot.exit_code, 0)
                self.assertEqual(slot.status, "error")
                self.assertIn("stream stall watchdog", slot.error)
                self.assertTrue(any("stream stall watchdog" in ln for ln in slot.logs))
            finally:
                mgr.close()

        # 2. Pi exits 0 cleanly (stopReason="stop") WITHOUT creating src/<world>.js -> must be status="error"
        empty_stop_script = (
            "import json; "
            "print(json.dumps({'type': 'message_start', 'message': {'role': 'assistant'}})); "
            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop', 'usage': {'output': 500, 'input': 100, 'cacheRead': 0}}}))"
        )
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "src").mkdir()
            mgr = arena.ArenaManager(root=run_dir)
            try:
                mgr.backend = "pi"
                mgr.mode = "fixed-engine"
                mgr.run_dir = run_dir
                mgr.max_retries = 0
                slot = arena.AgentSlot({"id": "coral-reef-galleon", "index": "11", "title": "Coral Reef Galleon"})
                slot.status = "coding"
                slot.started_mono = 1.0
                mgr.slots = [slot]
                mgr.slots_by_id = {slot.id: slot}
                with mock.patch.object(arena, "build_command", return_value=[sys.executable, "-c", empty_stop_script]):
                    mgr._run_subprocess_slot(slot)
                self.assertEqual(slot.exit_code, 0)
                self.assertEqual(slot.status, "error")
                self.assertIn("missing deliverable", slot.error)
                self.assertIn("src/coral-reef-galleon.js", slot.error)
            finally:
                mgr.close()

        # 3. Clean exit 0 WITH deliverable present -> status="done"
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "src").mkdir()
            (run_dir / "src" / "cyberpunk-alley.js").write_text("// ok scene\n", encoding="utf-8")
            mgr = arena.ArenaManager(root=run_dir)
            try:
                mgr.backend = "pi"
                mgr.mode = "fixed-engine"
                mgr.run_dir = run_dir
                mgr.max_retries = 0
                slot = arena.AgentSlot({"id": "cyberpunk-alley", "index": "07", "title": "Cyberpunk Alley"})
                slot.status = "coding"
                slot.started_mono = 1.0
                mgr.slots = [slot]
                mgr.slots_by_id = {slot.id: slot}
                with mock.patch.object(arena, "build_command", return_value=[sys.executable, "-c", empty_stop_script]):
                    mgr._run_subprocess_slot(slot)
                self.assertEqual(slot.status, "done")
                self.assertEqual(slot.error, "")
            finally:
                mgr.close()

    def test_preview_missing_html_renders_dark_status_or_assembles_from_src(self):
        import io

        hub = arena.ArenaHub()
        handler_cls = arena.make_handler(hub)

        class FakeSocket:
            def __init__(self, raw_req: bytes):
                self._rfile = io.BytesIO(raw_req)
                self._wfile = io.BytesIO()

            def makefile(self, mode, *args, **kwargs):
                return self._rfile if "r" in mode else self._wfile

            def sendall(self, data):
                self._wfile.write(data)

        def get_raw(path):
            raw = f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("utf-8")
            sock = FakeSocket(raw)
            handler_cls(sock, ("127.0.0.1", 0), None)
            resp = sock._wfile.getvalue()
            head, _, resp_body = resp.partition(b"\r\n\r\n")
            status_line = head.split(b"\r\n", 1)[0].decode("utf-8")
            return int(status_line.split(" ", 2)[1]), resp_body.decode("utf-8", errors="replace")

        try:
            sess = hub.get_session()
            sid = sess.session_id
            with tempfile.TemporaryDirectory() as tmp:
                run_dir = Path(tmp)
                src_dir = run_dir / "src"
                src_dir.mkdir()
                sess.run_dir = run_dir

                # Case A: Missing both index.html and src/<world>.js -> styled dark 404 with error reason
                err_slot = arena.AgentSlot({"id": "medieval-castle", "index": "01", "title": "Medieval Castle"})
                err_slot.status = "error"
                err_slot.error = "stream stall watchdog triggered"
                sess.slots = [err_slot]
                sess.slots_by_id = {err_slot.id: err_slot}

                code, body = get_raw(f"/preview/s/{sid}/medieval-castle/index.html")
                self.assertEqual(code, 404)
                self.assertIn("3D Preview Unavailable", body)
                self.assertIn("#06080d", body)
                self.assertIn("stream stall watchdog triggered", body)

                # Case B: Missing index.html, but src/<world>.js + template exist -> on-the-fly 200 OK assembly
                (src_dir / "frame.html").write_text(
                    "<html><title>%%TITLE%% %%INDEX%%</title><div>%%MODEL_BADGE%%</div><script>%%ENGINE%%\n%%ART%%\n%%CONTROLS%%</script></html>",
                    encoding="utf-8",
                )
                (src_dir / "engine.js").write_text("/*ENGINE*/", encoding="utf-8")
                (src_dir / "controls.js").write_text("/*CONTROLS*/", encoding="utf-8")
                (src_dir / "cyberpunk-alley.js").write_text("/*CYBERPUNK_ART*/", encoding="utf-8")
                (run_dir / "tools").mkdir(parents=True, exist_ok=True)
                (run_dir / "tools" / "run.json").write_text(
                    json.dumps({"model": "Test <Model>", "sampling": {"thinking": "xhigh", "effort": "xhigh"}}),
                    encoding="utf-8",
                )
                ok_slot = arena.AgentSlot({"id": "cyberpunk-alley", "index": "07", "title": "Cyberpunk Alley"})
                ok_slot.status = "coding"
                sess.slots.append(ok_slot)
                sess.slots_by_id[ok_slot.id] = ok_slot

                code_asm, assembled = get_raw(f"/preview/s/{sid}/cyberpunk-alley/index.html?t=12345")
                self.assertEqual(code_asm, 200)
                self.assertIn("Cyberpunk Alley 07", assembled)
                self.assertIn("Test &lt;Model&gt;", assembled)
                self.assertIn("effort: <b>xhigh</b>", assembled)
                self.assertIn("/*CYBERPUNK_ART*/", assembled)
                # Must not write side-effect files to disk while agent is coding
                self.assertFalse((run_dir / "cyberpunk-alley" / "index.html").exists())
        finally:
            hub.close_all()


    def test_bounded_concurrency_worker_pool_queues_and_completes_all_worlds(self):
        import threading
        import time
        from unittest import mock

        mgr = arena.ArenaManager()
        active_now = 0
        max_active_seen = 0
        started_order = []
        counter_lock = threading.Lock()

        def fake_demo(slot, slot_idx):
            nonlocal active_now, max_active_seen
            with counter_lock:
                active_now += 1
                max_active_seen = max(max_active_seen, active_now)
                started_order.append(slot.id)
            try:
                time.sleep(0.12)
                with slot.lock:
                    if slot.status != "stopped":
                        slot.status = "done"
                        slot.exit_code = 0
                        slot.finished_at = arena.utc_now()
                        slot.finished_mono = time.monotonic()
            finally:
                with counter_lock:
                    active_now -= 1

        try:
            with self.assertRaises(ValueError):
                mgr.start_run({"count": 4, "parallel": arena.MAX_AGENTS + 1, "backend": "demo"})

            with mock.patch.object(mgr, "_run_demo_slot", side_effect=fake_demo):
                snap0 = mgr.start_run({"count": 6, "parallel": 2, "backend": "demo"})
                self.assertEqual(snap0["world_count"], 6)
                self.assertEqual(snap0["parallel_agents"], 2)

                # Stop world #6 while it is still queued -> worker pool must skip it cleanly
                sixth_id = snap0["agents"][5]["id"]
                mgr.stop_all(world_id=sixth_id)

                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    snap = mgr.aggregate_snapshot(include_logs=False)
                    self.assertLessEqual(snap["active_agents"], 2)
                    if not snap["running"]:
                        break
                    time.sleep(0.03)

                final = mgr.aggregate_snapshot(include_logs=False)
                self.assertFalse(final["running"])
                self.assertEqual(final["world_count"], 6)
                self.assertEqual(final["parallel_agents"], 2)
                self.assertEqual(final["done_agents"], 5)
                self.assertEqual(final["queued_agents"], 0)
                self.assertLessEqual(max_active_seen, 2)
                self.assertEqual(max_active_seen, 2)
                self.assertNotIn(sixth_id, started_order)
                self.assertEqual(mgr.slots_by_id[sixth_id].status, "stopped")

            # Passing parallel > count clamps cleanly to count
            with mock.patch.object(mgr, "_run_demo_slot", side_effect=fake_demo):
                snap_clamped = mgr.start_run({"count": 3, "parallel": 10, "backend": "demo"})
                self.assertEqual(snap_clamped["world_count"], 3)
                self.assertEqual(snap_clamped["parallel_agents"], 3)
                mgr.stop_all()

            # Omitting parallel defaults to DEFAULT_PARALLEL (4) when count > 4
            self.assertEqual(arena.DEFAULT_PARALLEL, 4)
            with mock.patch.object(mgr, "_run_demo_slot", side_effect=fake_demo):
                snap_def = mgr.start_run({"count": 24, "backend": "demo"})
                self.assertEqual(snap_def["world_count"], 24)
                self.assertEqual(snap_def["parallel_agents"], 4)
                mgr.stop_all()
        finally:
            mgr.close()

    def test_studio_mode_two_phase_orchestration_and_failure_handling(self):
        import threading
        import time
        from unittest import mock

        # 1. prepare_run copies studio build/preview/capture tools without pre-supplying reference engine.js
        with tempfile.TemporaryDirectory() as tmp:
            dest = prepare_run.prepare(
                "studio-4w",
                "StudioModel",
                worlds_count=4,
                parallel=2,
                mode="studio",
                dest_root=tmp,
            )
            self.assertTrue((dest / "tools" / "build.py").is_file())
            self.assertTrue((dest / "tools" / "preview.py").is_file())
            self.assertTrue((dest / "tools" / "capture.py").is_file())
            self.assertTrue((dest / "src").is_dir())
            self.assertTrue((dest / "docs").is_dir())
            self.assertFalse((dest / "src" / "engine.js").exists())
            self.assertFalse((dest / "src" / "frame.html").exists())
            self.assertFalse((dest / "docs" / "SCENE_GUIDE.md").exists())

            # Studio engine prompt names all 4 required shared files + anti-flickering
            cat = catalog.load_catalog()
            ep = arena.build_studio_engine_prompt(cat["worlds"][:4], prompt_style="creative", model="StudioModel", effort="high")
            for req_file in arena.STUDIO_ENGINE_FILES:
                self.assertIn(req_file, ep)
            self.assertIn("flickering", ep.lower())

        # 2. Two-phase execution: Phase 0 Lead Engine finishes BEFORE any Phase 1 scene starts
        mgr = arena.ArenaManager()
        events_order = []
        ev_lock = threading.Lock()
        lead_gate = threading.Event()

        def fake_studio_demo(slot, slot_idx):
            with ev_lock:
                events_order.append(("start", slot.id, slot.role))
            if slot.role == "engine":
                lead_gate.wait(timeout=3.0)
            else:
                time.sleep(0.08)
            with slot.lock:
                if mgr.stop_event.is_set() or slot.status == "stopped":
                    return
                slot.status = "done"
                slot.exit_code = 0
                slot.finished_at = arena.utc_now()
                slot.finished_mono = time.monotonic()
            with ev_lock:
                events_order.append(("done", slot.id, slot.role))

        try:
            with mock.patch.object(mgr, "_run_demo_slot", side_effect=fake_studio_demo):
                snap0 = mgr.start_run({"count": 3, "parallel": 2, "backend": "demo", "mode": "studio", "model": "StudioCluster"})
                self.assertEqual(snap0["mode"], "studio")
                self.assertEqual(snap0["phase"], "engine")
                self.assertEqual(snap0["world_count"], 3)
                self.assertEqual(snap0["agents"][0]["id"], arena.STUDIO_ENGINE_ID)
                self.assertEqual(snap0["agents"][0]["role"], "engine")

                time.sleep(0.15)
                # While Phase 0 is still running, zero scene workers have started
                with ev_lock:
                    scene_starts = [e for e in events_order if e[2] != "engine"]
                self.assertEqual(scene_starts, [])
                self.assertEqual(mgr.aggregate_snapshot()["phase"], "engine")

                # Release Phase 0 -> Phase 1 scene workers run and finish cleanly
                lead_gate.set()
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    st = mgr.aggregate_snapshot(include_logs=False)
                    if not st["running"]:
                        break
                    time.sleep(0.03)

                final = mgr.aggregate_snapshot(include_logs=False)
                self.assertFalse(final["running"])
                self.assertEqual(final["phase"], "done")
                self.assertEqual(final["world_count"], 3)
                self.assertEqual(final["done_agents"], 3)
                self.assertEqual(final["error_agents"], 0)
                # Verify engine completed strictly before any scene started
                done_engine_idx = events_order.index(("done", arena.STUDIO_ENGINE_ID, "engine"))
                first_scene_idx = next(i for i, e in enumerate(events_order) if e[2] == "scene")
                self.assertLess(done_engine_idx, first_scene_idx)

            # 3. If Phase 0 Lead Engine fails, scene workers are NOT started and are cleanly marked error
            events_fail = []

            def fake_fail_lead(slot, slot_idx):
                events_fail.append(slot.id)
                if slot.role == "engine":
                    with slot.lock:
                        slot.status = "error"
                        slot.error = "missing src/engine.js"
                        slot.finished_at = arena.utc_now()
                        slot.finished_mono = time.monotonic()

            with mock.patch.object(mgr, "_run_demo_slot", side_effect=fake_fail_lead):
                mgr.start_run({"count": 2, "backend": "demo", "mode": "studio"})
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if not mgr.aggregate_snapshot()["running"]:
                        break
                    time.sleep(0.03)
                fail_snap = mgr.aggregate_snapshot()
                self.assertFalse(fail_snap["running"])
                self.assertEqual(events_fail, [arena.STUDIO_ENGINE_ID])
                scene_statuses = [a["status"] for a in fail_snap["agents"] if a["role"] != "engine"]
                self.assertEqual(scene_statuses, ["error", "error"])
        finally:
            mgr.close()


    def test_prefill_live_state_and_throughput_metrics(self):
        slot = arena.AgentSlot({"id": "medieval-castle", "index": "01", "title": "Medieval Castle"})
        slot.status = "coding"
        t0 = 20000.0
        slot.started_mono = t0

        # 1. Turn starts -> agent is actively prefilling
        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_start", "message": {"role": "assistant"}})),
            t0,
        )
        d_pf = slot.to_dict(now_mono=t0 + 3.5)
        self.assertTrue(d_pf["prefilling"])
        self.assertAlmostEqual(d_pf["live_prefill_s"], 3.5, delta=0.1)

        # 2. First delta arrives at t0 + 4.0s -> prefilling ends, last_ttft_s recorded immediately
        slot.apply_stream_event(
            arena.parse_stream_event(
                json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "Hello"}})
            ),
            t0 + 4.0,
        )
        d_dec = slot.to_dict(now_mono=t0 + 5.0)
        self.assertFalse(d_dec["prefilling"])
        self.assertEqual(d_dec["live_prefill_s"], 0.0)
        self.assertAlmostEqual(d_dec["last_ttft_s"], 4.0, delta=0.05)

        # 3. Turn finishes with 4,000 uncached input tokens -> prefill_tok_s = 1000.0 tok/s, mean_ttft_s = 4.0s
        slot.apply_stream_event(
            arena.parse_stream_event(
                json.dumps(
                    {
                        "type": "message_end",
                        "message": {
                            "id": "pf-1",
                            "role": "assistant",
                            "stopReason": "stop",
                            "usage": {"input": 4000, "output": 200, "cacheRead": 12000},
                        },
                    }
                )
            ),
            t0 + 10.0,
        )
        d_done = slot.to_dict(now_mono=t0 + 10.0)
        self.assertAlmostEqual(d_done["prefill_tok_s"], 1000.0, delta=1.0)
        self.assertAlmostEqual(d_done["mean_ttft_s"], 4.0, delta=0.05)
        self.assertAlmostEqual(d_done["prefill_s"], 4.0, delta=0.05)

        mgr = arena.ArenaManager()
        try:
            mgr.backend = "pi"
            mgr.running = True
            mgr.started_mono = t0
            mgr.slots = [slot]
            mgr.slots_by_id = {slot.id: slot}
            snap = mgr.aggregate_snapshot(include_logs=False)
            self.assertEqual(snap["prefilling_agents"], 0)
            self.assertAlmostEqual(snap["prefill_tok_s"], 1000.0, delta=1.0)
            self.assertAlmostEqual(snap["mean_ttft_s"], 4.0, delta=0.05)
            self.assertAlmostEqual(snap["total_prefill_s"], 4.0, delta=0.05)
            self.assertAlmostEqual(snap["peak_prefill_tok_s"], 1000.0, delta=1.0)
            self.assertAlmostEqual(snap["mean_prefill_tok_s"], 1000.0, delta=1.0)

            # 4. Overlapping prefill across 2 concurrent agents doubles Peak & Cluster Mean
            # Agent 1: [t0, t0+4] 4,000 tok (1,000 tok/s)
            # Agent 2: [t0, t0+4] 8,000 tok (2,000 tok/s) -> overlap Peak = 3,000 tok/s
            # Agent 2 later turn: [t0+60, t0+64] 4,000 tok (1,000 tok/s) -> union wall = 8s, total = 16,000 -> Mean = 2,000 tok/s
            agg = arena.compute_prefill_aggregates(
                [(t0, t0 + 4.0, 4000), (t0, t0 + 4.0, 8000), (t0 + 60.0, t0 + 64.0, 4000)],
                now_mono=t0 + 65.0,
                prefilling_agents=2,
                per_agent_prefill_tok_s=1333.3,
            )
            self.assertAlmostEqual(agg["peak_prefill_tok_s"], 3000.0, delta=1.0)
            self.assertAlmostEqual(agg["mean_prefill_tok_s"], 2000.0, delta=1.0)
            self.assertAlmostEqual(agg["prefill_wall_s"], 8.0, delta=0.05)
            self.assertGreater(agg["agg_prefill_tok_s"], 2000.0)
        finally:
            mgr.close()

    def test_prefill_edge_cases_and_invariants(self):
        # 1. Provider holding HTTP headers / message_start until prefill finishes (Anthropic/Hunyuan/proxy):
        #    turn_start fires at t0, message_start arrives 5.0s later, first delta 0.01s after that -> TTFT must be 5.01s, NOT 0.01s!
        slot = arena.AgentSlot({"id": "pirate-cove", "index": "04", "title": "Pirate Cove"})
        slot.status = "coding"
        t0 = 30000.0
        slot.started_mono = t0
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "turn_start"})), t0)
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "message_start", "message": {"role": "user"}})), t0 + 0.001)
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "message_end", "message": {"role": "user"}})), t0 + 0.002)
        self.assertTrue(slot.to_dict(now_mono=t0 + 2.5)["prefilling"])
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "message_start", "message": {"role": "assistant"}})), t0 + 5.0)
        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "thinking_delta", "delta": "Plan"}})),
            t0 + 5.01,
        )
        slot.apply_stream_event(
            arena.parse_stream_event(
                json.dumps(
                    {
                        "type": "message_end",
                        "message": {
                            "id": "hdr-1",
                            "role": "assistant",
                            "stopReason": "stop",
                            "usage": {"input": 5010, "output": 200, "cacheRead": 10000},
                        },
                    }
                )
            ),
            t0 + 15.0,
        )
        d1 = slot.to_dict(now_mono=t0 + 15.0)
        self.assertAlmostEqual(d1["mean_ttft_s"], 5.01, delta=0.05)
        self.assertAlmostEqual(d1["prefill_tok_s"], 1000.0, delta=5.0)
        self.assertAlmostEqual(d1["model_call_s"], 15.0, delta=0.05)

        # 2. 100% cache-hit turn (input == 0) records TTFT without diluting prefill_seconds or prefill_tok_s
        slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "turn_start"})), t0 + 20.0)
        slot.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "OK"}})),
            t0 + 21.0,
        )
        slot.apply_stream_event(
            arena.parse_stream_event(
                json.dumps(
                    {
                        "type": "message_end",
                        "message": {
                            "id": "cache-100",
                            "role": "assistant",
                            "stopReason": "stop",
                            "usage": {"input": 0, "output": 50, "cacheRead": 15000},
                        },
                    }
                )
            ),
            t0 + 22.0,
        )
        d2 = slot.to_dict(now_mono=t0 + 22.0)
        self.assertAlmostEqual(d2["prefill_tok_s"], 1000.0, delta=5.0)
        self.assertAlmostEqual(d2["prefill_s"], 5.01, delta=0.05)
        self.assertAlmostEqual(d2["mean_ttft_s"], (5.01 + 1.0) / 2.0, delta=0.05)

        # 3. cacheWrite (Anthropic/Bedrock/Vertex) counts as freshly prefilled uncached input
        slot_cw = arena.AgentSlot({"id": "jungle-temple", "index": "05", "title": "Jungle Temple"})
        slot_cw.status = "coding"
        slot_cw.started_mono = t0
        slot_cw.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "turn_start"})), t0)
        slot_cw.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "toolcall_start", "toolName": "list_files"}})),
            t0 + 3.0,
        )
        slot_cw.apply_stream_event(
            arena.parse_stream_event(
                json.dumps(
                    {
                        "type": "message_end",
                        "message": {
                            "id": "cw-1",
                            "role": "assistant",
                            "stopReason": "toolUse",
                            "usage": {"input": 10, "cacheWrite": 8990, "cacheRead": 3000, "output": 80},
                        },
                    }
                )
            ),
            t0 + 4.0,
        )
        d_cw = slot_cw.to_dict(now_mono=t0 + 4.0)
        self.assertEqual(d_cw["input_tokens"], 9000)
        self.assertAlmostEqual(d_cw["prefill_tok_s"], 3000.0, delta=5.0)
        self.assertAlmostEqual(d_cw["cache_hit_ratio"], 3000 / 12000, places=4)

        # 4. Missing turn_start/message_start before first delta must NOT fabricate 0.01s TTFT or 1M tok/s prefill
        slot_nostart = arena.AgentSlot({"id": "alpine-village", "index": "08", "title": "Alpine Village"})
        slot_nostart.status = "coding"
        slot_nostart.started_mono = t0
        slot_nostart.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "content_block_delta", "delta": {"text": "Hello"}})),
            t0 + 2.0,
        )
        slot_nostart.apply_stream_event(
            arena.parse_stream_event(
                json.dumps({"type": "assistant", "message": {"id": "ns-1", "usage": {"input_tokens": 12000, "output_tokens": 100}}})
            ),
            t0 + 5.0,
        )
        d_ns = slot_nostart.to_dict(now_mono=t0 + 5.0)
        self.assertEqual(d_ns["prefill_tok_s"], 0.0)
        self.assertEqual(d_ns["mean_ttft_s"], 0.0)
        self.assertEqual(d_ns["last_ttft_s"], 0.0)

        # 5. Fast prefill (< 0.1s): cluster Mean must equal Per-Agent Mean (no 0.1s floor inflation)
        slot_fast = arena.AgentSlot({"id": "desert-oasis", "index": "12", "title": "Desert Oasis"})
        slot_fast.status = "coding"
        slot_fast.started_mono = t0
        slot_fast.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "turn_start"})), t0)
        slot_fast.apply_stream_event(
            arena.parse_stream_event(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "x"}})),
            t0 + 0.05,
        )
        slot_fast.apply_stream_event(
            arena.parse_stream_event(
                json.dumps({"type": "message_end", "message": {"id": "fast-1", "role": "assistant", "usage": {"input": 400, "output": 20}}})
            ),
            t0 + 0.25,
        )
        d_fast = slot_fast.to_dict(now_mono=t0 + 0.25)
        self.assertAlmostEqual(d_fast["prefill_tok_s"], 8000.0, delta=5.0)
        agg_fast = arena.compute_prefill_aggregates(slot_fast.prefill_intervals, now_mono=t0 + 0.25)
        self.assertAlmostEqual(agg_fast["mean_prefill_tok_s"], 8000.0, delta=5.0)
        self.assertAlmostEqual(agg_fast["peak_prefill_tok_s"], 8000.0, delta=5.0)

        # 6. Rolling live rate uses active prefill union wall time inside window (not window_s=15s),
        #    active_est is bounded by peak_prefill_tok_s, and paused/stopped runs report 0.0 live rate
        agg_recent = arena.compute_prefill_aggregates(
            [(t0, t0 + 2.0, 6000)],
            now_mono=t0 + 5.0,
            prefilling_agents=0,
            per_agent_prefill_tok_s=3000.0,
            window_s=15.0,
            active=True,
        )
        self.assertAlmostEqual(agg_recent["agg_prefill_tok_s"], 3000.0, delta=1.0)
        agg_capped = arena.compute_prefill_aggregates(
            [(t0, t0 + 2.0, 4000)],
            now_mono=t0 + 5.0,
            prefilling_agents=15,
            per_agent_prefill_tok_s=2000.0,
            active=True,
        )
        self.assertLessEqual(agg_capped["agg_prefill_tok_s"], agg_capped["peak_prefill_tok_s"])
        agg_paused = arena.compute_prefill_aggregates(
            [(t0, t0 + 2.0, 6000)],
            now_mono=t0 + 5.0,
            prefilling_agents=0,
            per_agent_prefill_tok_s=3000.0,
            active=False,
        )
        self.assertEqual(agg_paused["agg_prefill_tok_s"], 0.0)
        self.assertAlmostEqual(agg_paused["mean_prefill_tok_s"], 3000.0, delta=1.0)
        self.assertAlmostEqual(agg_paused["peak_prefill_tok_s"], 3000.0, delta=1.0)

        # 7. _persist_run_telemetry + stats.compile_stats preserve exact prefill & TTFT stats
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "pf-run"
            prepare_run.prepare("pf-run", "TestModel", worlds_count=1, parallel=1, mode="scratch", dest_root=Path(tmp))
            (dest / "medieval-castle" / "index.html").write_text("<!doctype html><canvas></canvas>")
            mgr = arena.ArenaManager(root=dest)
            try:
                mgr.backend = "pi"
                mgr.run_dir = dest
                slot_p = arena.AgentSlot({"id": "medieval-castle", "index": "01", "title": "Medieval Castle"})
                slot_p.status = "done"
                slot_p.started_at = "2026-12-19T07:00:00Z"
                slot_p.finished_at = "2026-12-19T07:01:00Z"
                slot_p.started_mono = t0
                slot_p.finished_mono = t0 + 60.0
                slot_p.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "turn_start"})), t0)
                slot_p.apply_stream_event(
                    arena.parse_stream_event(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "hi"}})),
                    t0 + 4.0,
                )
                slot_p.apply_stream_event(
                    arena.parse_stream_event(
                        json.dumps({"type": "message_end", "message": {"id": "p1", "role": "assistant", "usage": {"input": 8000, "output": 400, "cacheRead": 12000}}})
                    ),
                    t0 + 14.0,
                )
                mgr.slots = [slot_p]
                mgr.slots_by_id = {slot_p.id: slot_p}
                mgr._persist_run_telemetry()
            finally:
                mgr.close()
            compiled = stats.compile_stats(dest)
            self.assertAlmostEqual(compiled["totals"]["mean_ttft_seconds"], 4.0, delta=0.05)
            self.assertAlmostEqual(compiled["totals"]["prefill_tok_s_per_agent"], 2000.0, delta=1.0)
            self.assertAlmostEqual(compiled["totals"]["mean_prefill_tok_s"], 2000.0, delta=1.0)
            self.assertAlmostEqual(compiled["totals"]["peak_prefill_tok_s"], 2000.0, delta=1.0)

    def test_session_pause_resume_and_live_concurrency_api(self):
        import io
        import threading
        import time
        from unittest import mock

        # 1. Verify build_command includes --session-dir and --session-id for Pi resume
        cmd = arena.build_command(
            "pi",
            "Build world",
            {"id": "medieval-castle"},
            Path("/tmp"),
            model="test-model",
            provider="local",
            session_dir="/tmp/run/.captures/agents/medieval-castle/pi-sessions",
            session_id="medieval-castle",
        )
        self.assertIn("--session-dir", cmd)
        self.assertIn("/tmp/run/.captures/agents/medieval-castle/pi-sessions", cmd)
        self.assertIn("--session-id", cmd)
        self.assertIn("medieval-castle", cmd)

        # Studio Lead Engine Architect ID (__studio_engine__) must be sanitized to start/end with alphanumeric
        studio_cmd = arena.build_command(
            "pi",
            "Build studio engine",
            {"id": arena.STUDIO_ENGINE_ID},
            Path("/tmp"),
            model="test-model",
            session_id=arena.STUDIO_ENGINE_ID,
        )
        sid_idx = studio_cmd.index("--session-id") + 1
        self.assertEqual(studio_cmd[sid_idx], "studio_engine")
        self.assertRegex(studio_cmd[sid_idx], r"^[A-Za-z0-9][A-Za-z0-9._-]*[A-Za-z0-9]$")

        # 2. Verify Pause/Resume + Live Concurrency via HTTP endpoints
        hub = arena.ArenaHub()
        handler_cls = arena.make_handler(hub)

        class FakeSocket:
            def __init__(self, raw_req: bytes):
                self._rfile = io.BytesIO(raw_req)
                self._wfile = io.BytesIO()

            def makefile(self, mode, *args, **kwargs):
                return self._rfile if "r" in mode else self._wfile

            def sendall(self, data):
                self._wfile.write(data)

        def post_json(path, payload):
            body_bytes = json.dumps(payload).encode("utf-8")
            raw = (
                f"POST {path} HTTP/1.1\r\n"
                f"Host: 127.0.0.1\r\n"
                f"Content-Type: application/json\r\n"
                f"Content-Length: {len(body_bytes)}\r\n\r\n"
            ).encode("utf-8") + body_bytes
            sock = FakeSocket(raw)
            handler_cls(sock, ("127.0.0.1", 0), None)
            resp = sock._wfile.getvalue()
            head, _, resp_body = resp.partition(b"\r\n\r\n")
            status = int(head.split(b"\r\n", 1)[0].decode("utf-8").split(" ", 2)[1])
            return status, json.loads(resp_body.decode("utf-8"))

        gate = threading.Event()
        active_now = 0
        max_active = 0
        lock = threading.Lock()

        def controllable_demo(mgr_self, slot, slot_idx):
            nonlocal active_now, max_active
            with lock:
                active_now += 1
                max_active = max(max_active, active_now)
            try:
                while slot.demo_step < 4:
                    if mgr_self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                        return
                    time.sleep(0.05)
                    if gate.is_set():
                        with slot.lock:
                            slot.demo_step += 1
                            slot.committed_output_tokens += 50
                            slot.output_tokens = slot.committed_output_tokens
                with slot.lock:
                    if mgr_self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                        return
                    slot.status = "done"
                    slot.exit_code = 0
                    slot.finished_at = arena.utc_now()
                    slot.finished_mono = time.monotonic()
            finally:
                with lock:
                    active_now -= 1

        try:
            sess = hub.get_session()
            sid = sess.session_id
            with mock.patch.object(arena.ArenaManager, "_run_demo_slot", controllable_demo):
                # Start 4 worlds with parallel=1
                code, st = post_json(
                    "/api/start",
                    {
                        "session_id": sid,
                        "count": 4,
                        "parallel": 1,
                        "backend": "demo",
                        "mode": "fixed-engine",
                        "model": "Pause Test",
                        "auto_finalize": False,
                    },
                )
                self.assertEqual(code, 200)
                time.sleep(0.15)
                snap1 = sess.aggregate_snapshot()
                self.assertEqual(snap1["active_agents"], 1)
                self.assertEqual(snap1["queued_agents"], 3)

                # Scale concurrency up live from 1 -> 3
                code_p, st_p = post_json("/api/parallel", {"session_id": sid, "parallel": 3})
                self.assertEqual(code_p, 200)
                self.assertEqual(st_p["parallel_agents"], 3)
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and sess.aggregate_snapshot()["active_agents"] < 3:
                    time.sleep(0.05)
                self.assertEqual(sess.aggregate_snapshot()["active_agents"], 3)

                # Pause the session -> active drops to 0, paused=True, running=True
                code_pause, st_pause = post_json("/api/pause", {"session_id": sid})
                self.assertEqual(code_pause, 200)
                self.assertTrue(st_pause["running"])
                self.assertTrue(st_pause["paused"])
                self.assertEqual(st_pause["active_agents"], 0)
                self.assertEqual(st_pause["paused_agents"], 3)
                elapsed_at_pause = st_pause["elapsed_s"]
                time.sleep(0.25)
                self.assertAlmostEqual(sess.aggregate_snapshot()["elapsed_s"], elapsed_at_pause, delta=0.15)

                # Lower concurrency to 2 while paused, then Resume and open completion gate
                code_p2, _ = post_json("/api/parallel", {"session_id": sid, "parallel": 2})
                self.assertEqual(code_p2, 200)
                gate.set()
                code_res, st_res = post_json("/api/resume", {"session_id": sid})
                self.assertEqual(code_res, 200)
                self.assertFalse(st_res["paused"])

                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and sess.running:
                    time.sleep(0.05)

                final = sess.aggregate_snapshot()
                self.assertFalse(final["running"])
                self.assertFalse(final["paused"])
                self.assertEqual(final["done_agents"], 4)
                resumed_slots = [a for a in final["agents"] if a.get("resume_count", 0) >= 1]
                self.assertEqual(len(resumed_slots), 3)
                self.assertGreaterEqual(max_active, 3)
        finally:
            hub.close_all()

    def test_single_agent_pause_and_resume_preserves_other_agents(self):
        import threading
        import time
        from unittest import mock

        hub = arena.ArenaHub()
        gate_all = threading.Event()

        def controlled_demo(mgr_self, slot, slot_idx):
            target_steps = 3
            while slot.demo_step < target_steps:
                if mgr_self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                    return
                time.sleep(0.04)
                if gate_all.is_set():
                    with slot.lock:
                        slot.demo_step += 1
                        slot.committed_output_tokens += 40
                        slot.output_tokens = slot.committed_output_tokens
            with slot.lock:
                if mgr_self.stop_event.is_set() or slot.status in ("stopped", "paused"):
                    return
                slot.status = "done"
                slot.exit_code = 0
                slot.finished_at = arena.utc_now()
                slot.finished_mono = time.monotonic()

        try:
            sess = hub.get_session()
            sid = sess.session_id
            with mock.patch.object(arena.ArenaManager, "_run_demo_slot", controlled_demo):
                # 5 worlds with parallel=3 -> 3 coding, 2 queued
                hub.start_run(
                    {
                        "count": 5,
                        "parallel": 3,
                        "backend": "demo",
                        "mode": "fixed-engine",
                        "model": "Single Pause Test",
                        "auto_finalize": False,
                    },
                    session_id=sid,
                )
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and sess.aggregate_snapshot()["active_agents"] < 3:
                    time.sleep(0.03)
                snap0 = sess.aggregate_snapshot()
                self.assertEqual(snap0["active_agents"], 3)
                self.assertEqual(snap0["queued_agents"], 2)

                first_id = sess.slots[0].id
                # Pause ONLY the first active agent -> active MUST drop to 2 and NOT backfill from queued
                st_p = hub.pause_session(session_id=sid, world_id=first_id)
                self.assertTrue(st_p["running"])
                self.assertFalse(st_p["paused"])
                self.assertEqual(st_p["paused_agents"], 1)
                time.sleep(0.25)
                snap_held = sess.aggregate_snapshot()
                self.assertEqual(snap_held["active_agents"], 2, "Pausing an active agent must reduce active count without backfilling")
                self.assertEqual(snap_held["queued_agents"], 2, "Queued worlds must NOT backfill a manually paused slot")
                self.assertEqual(snap_held["paused_agents"], 1)

                # Let the remaining 4 non-paused worlds finish (still capped at 2 concurrent!)
                gate_all.set()
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline and sess.aggregate_snapshot()["done_agents"] < 4:
                    time.sleep(0.05)

                mid = sess.aggregate_snapshot()
                self.assertEqual(mid["done_agents"], 4)
                self.assertEqual(mid["paused_agents"], 1)
                self.assertTrue(mid["running"], "Session must stay alive while 1 agent is individually paused")
                self.assertEqual(sess.slots_by_id[first_id].status, "paused")

                # Resume just that single agent and let it finish
                hub.resume_session(session_id=sid, world_id=first_id)

                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and sess.running:
                    time.sleep(0.05)

                end = sess.aggregate_snapshot()
                self.assertFalse(end["running"])
                self.assertEqual(end["done_agents"], 5)
                self.assertEqual(end["paused_agents"], 0)
                self.assertEqual(sess.slots_by_id[first_id].resume_count, 1)
        finally:
            hub.close_all()

    def test_pause_resume_preserves_in_flight_output_tokens_monotonically(self):
        hub = arena.ArenaHub()
        try:
            sess = hub.get_session()
            slot = arena.AgentSlot({"id": "medieval-castle", "index": "01", "title": "Medieval Castle"})
            slot.status = "coding"
            slot.started_mono = 100.0
            sess.running = True
            sess.started_mono = 100.0
            sess.slots = [slot]
            sess.slots_by_id = {slot.id: slot}

            # 1. Completed turn 1: 1,000 authoritative output tokens
            slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "turn_start"})), 101.0)
            slot.apply_stream_event(
                arena.parse_stream_event(
                    json.dumps(
                        {
                            "type": "message_end",
                            "message": {"id": "m1", "role": "assistant", "stopReason": "stop", "usage": {"output": 1000, "input": 500, "cacheRead": 0}},
                        }
                    )
                ),
                110.0,
            )
            self.assertEqual(slot.output_tokens, 1000)

            # 2. Mid-turn 2: stream 4,000 chars (~1,000 estimated tokens) before Pause
            slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "turn_start"})), 112.0)
            slot.apply_stream_event(
                arena.parse_stream_event(
                    json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "thinking_delta", "delta": "x" * 4000}})
                ),
                120.0,
            )
            pre_pause_tokens = slot.output_tokens
            self.assertEqual(pre_pause_tokens, 2000)

            # 3. Pause session mid-turn -> in-flight tokens MUST be banked, never discarded
            snap_paused = sess.pause_run()
            self.assertEqual(snap_paused["total_output_tokens"], 2000)
            self.assertEqual(slot.committed_output_tokens, 2000)
            self.assertEqual(slot.output_tokens, 2000)

            # 4. Trailing aborted message_end while paused must be ignored
            slot.apply_stream_event(
                arena.parse_stream_event(
                    json.dumps({"type": "message_end", "message": {"role": "assistant", "stopReason": "aborted", "usage": {"output": 0}}})
                ),
                121.0,
            )
            self.assertEqual(slot.last_assistant_error, "")
            self.assertEqual(slot.output_tokens, 2000)

            # 5. Resume & stream new delta -> output_tokens MUST rise monotonically, NEVER drop to ~1001
            slot.status = "coding"
            sess.paused = False
            slot.apply_stream_event(arena.parse_stream_event(json.dumps({"type": "turn_start"})), 130.0)
            slot.apply_stream_event(
                arena.parse_stream_event(
                    json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "y" * 400}})
                ),
                132.0,
            )
            self.assertGreater(slot.output_tokens, pre_pause_tokens)
            self.assertEqual(slot.output_tokens, 2100)

            # 6. Turn finishes with authoritative 500 tokens -> 2000 banked + 500 = 2500
            slot.apply_stream_event(
                arena.parse_stream_event(
                    json.dumps(
                        {
                            "type": "message_end",
                            "message": {"id": "m2", "role": "assistant", "stopReason": "stop", "usage": {"output": 500, "input": 200, "cacheRead": 1000}},
                        }
                    )
                ),
                136.0,
            )
            self.assertEqual(slot.output_tokens, 2500)
        finally:
            hub.close_all()

    def test_preview_max_passes_hard_enforcement_and_tightened_prompt(self):
        import preview

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            (root / "tools" / "run.json").write_text(
                json.dumps({"budget": {"max_passes": 3}}),
                encoding="utf-8",
            )
            self.assertEqual(preview.get_max_passes(root), 3)

            for expected in (1, 2, 3):
                allowed, used, limit = preview.check_and_record_preview_pass("jungle-temple", root=root)
                self.assertTrue(allowed)
                self.assertEqual(used, expected)
                self.assertEqual(limit, 3)

            # 4th call must be blocked hard without incrementing past 3
            allowed4, used4, limit4 = preview.check_and_record_preview_pass("jungle-temple", root=root)
            self.assertFalse(allowed4)
            self.assertEqual(used4, 3)
            self.assertEqual(limit4, 3)
            self.assertEqual(preview.read_preview_passes("jungle-temple", root=root), 3)

            # Separate world has its own independent budget
            allowed_other, used_other, _ = preview.check_and_record_preview_pass("medieval-castle", root=root)
            self.assertTrue(allowed_other)
            self.assertEqual(used_other, 1)

            # ignore_budget escape hatch still allows manual override
            allowed_override, used_override, limit_override = preview.check_and_record_preview_pass(
                "jungle-temple", root=root, ignore_budget=True
            )
            self.assertTrue(allowed_override)
            self.assertEqual(used_override, 4)
            self.assertIsNone(limit_override)

        # Prompt states hard enforcement and consolidated edit discipline
        p_fixed = arena.build_worker_prompt(
            {"id": "jungle-temple", "title": "Jungle Temple"},
            mode="fixed-engine",
            max_passes=3,
        )
        self.assertIn("HARD LIMIT: at most 3 visual preview passes", p_fixed)
        self.assertIn("hard-enforced by `tools/preview.py`", p_fixed)
        self.assertIn("consolidated edits", p_fixed)

        p_scratch = arena.build_worker_prompt(
            {"id": "jungle-temple", "title": "Jungle Temple"},
            mode="scratch",
            max_passes=3,
        )
        self.assertIn("HARD LIMIT: at most 3 visual preview passes", p_scratch)
        self.assertIn("python3 tools/preview.py jungle-temple", p_scratch)
        self.assertIn("window.__VOXEL_BENCH__", p_scratch)

        with tempfile.TemporaryDirectory() as tmp2:
            dest_s = prepare_run.prepare("scratch-preview-check", "TestModel", worlds_count=2, parallel=2, mode="scratch", dest_root=tmp2)
            self.assertTrue((dest_s / "tools" / "preview.py").is_file())
            self.assertFalse((dest_s / "tools" / "build.py").is_file())

    def test_film_scene_opts_includes_mode_prompt_style_and_effort(self):
        import film

        stats = {
            "model": "deepseek-v4.1-flash",
            "mode": "studio",
            "prompt_style": "creative",
            "sampling": {"thinking": "max", "effort": "max"},
            "run": "arena-24w-studio-test",
            "scenes": [
                {
                    "id": "jungle-temple",
                    "index": "05",
                    "title": "Jungle Temple",
                    "rendered_voxels": 25000,
                    "output_tokens": 42000,
                    "model_tok_s": 22.0,
                    "iterations": 3,
                    "duration_label": "4m 10s",
                }
            ],
        }
        opts = film.scene_opts(stats["scenes"][0], stats)
        self.assertEqual(opts["runMode"], "studio")
        self.assertEqual(opts["promptStyle"], "creative")
        self.assertEqual(opts["effort"], "max")

    def test_local_past_runs_scanner_loader_and_http_api(self):
        import io
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Minimal gallery index + worlds.json at root
            (root / "index.html").write_text("<!doctype html><title>Gallery</title>")
            (root / "worlds.json").write_text((catalog.ROOT / "worlds.json").read_text(encoding="utf-8"))

            # 1. Create a stored run under runs/ with stats, contact-sheet.png, highlight-reel.mp4, showcase.mp4
            run_dir = prepare_run.prepare(
                "past-scratch-2w",
                "PastModel",
                hardware="4x DGX Spark",
                worlds_count=2,
                parallel=2,
                mode="scratch",
                dest_root=root / "runs",
            )
            (run_dir / "medieval-castle" / "index.html").write_text("<!doctype html><canvas></canvas>")
            (run_dir / "medieval-castle" / "showcase.mp4").write_bytes(b"0123456789abcdef")
            (run_dir / "contact-sheet.png").write_bytes(b"PNGDATA")
            (run_dir / "highlight-reel.mp4").write_bytes(b"MP4REEL")
            (run_dir / "benchmark-stats.json").write_text(
                json.dumps(
                    {
                        "run": "past-scratch-2w",
                        "model": "PastModel",
                        "hardware": "4x DGX Spark",
                        "mode": "scratch",
                        "prompt_style": "creative",
                        "world_count": 2,
                        "parallel_agents": 2,
                        "generated_at": "2026-12-19T12:00:00Z",
                        "scenes": [
                            {
                                "id": "medieval-castle",
                                "index": "01",
                                "title": "Medieval Castle",
                                "rendered_voxels": 42000,
                                "output_tokens": 12000,
                                "input_tokens": 3000,
                                "cache_read_tokens": 90000,
                                "model_calls": 6,
                                "iterations": 2,
                                "model_call_seconds": 120,
                                "decode_seconds": 100,
                                "mean_ttft_seconds": 3.33,
                                "agent_active_seconds": 150,
                                "browser_errors": 0,
                                "verified": True,
                            }
                        ],
                        "totals": {
                            "rendered_voxels": 42000,
                            "output_tokens": 12000,
                            "parallel_tok_s": 80.0,
                            "peak_parallel_tok_s": 110.0,
                            "prefill_tok_s_per_agent": 900.0,
                            "mean_prefill_tok_s": 1200.0,
                            "peak_prefill_tok_s": 1800.0,
                            "mean_ttft_seconds": 3.33,
                            "duration_seconds": 150,
                            "duration_label": "2m 30s",
                        },
                    }
                )
            )

            # 2. Create an example run under examples/ with contact-sheet.webp
            ex_dir = root / "examples" / "demo-example-1w"
            (ex_dir / "medieval-castle").mkdir(parents=True)
            (ex_dir / "medieval-castle" / "index.html").write_text("<!doctype html><canvas></canvas>")
            (ex_dir / "contact-sheet.webp").write_bytes(b"WEBPDATA")
            (ex_dir / "benchmark-stats.json").write_text(
                json.dumps({"run": "demo-example-1w", "model": "ExampleModel", "mode": "fixed-engine", "world_count": 1, "scenes": [{"id": "medieval-castle", "title": "Medieval Castle", "rendered_voxels": 10000}], "totals": {"rendered_voxels": 10000}})
            )

            # Scanner finds both runs/ and examples/
            scanned = arena.scan_local_runs(root)
            by_id = {r["run_id"]: r for r in scanned}
            self.assertIn("past-scratch-2w", by_id)
            self.assertIn("demo-example-1w", by_id)
            self.assertEqual(by_id["past-scratch-2w"]["built_count"], 1)
            self.assertEqual(by_id["past-scratch-2w"]["artifacts"]["showcases"], 1)
            self.assertEqual(by_id["past-scratch-2w"]["artifacts"]["contact_sheet_file"], "contact-sheet.png")
            self.assertEqual(by_id["demo-example-1w"]["source"], "examples")
            self.assertEqual(by_id["demo-example-1w"]["artifacts"]["contact_sheet_file"], "contact-sheet.webp")

            # Path traversal must be rejected
            with self.assertRaises(ValueError):
                arena.resolve_local_run_dir(root, "../outside")
            with self.assertRaises(FileNotFoundError):
                arena.resolve_local_run_dir(root, "runs/does-not-exist")

            # Hub + HTTP API verification
            hub = arena.ArenaHub(root=root)
            try:
                handler_cls = arena.make_handler(hub)

                class FakeSocket:
                    def __init__(self, raw_req: bytes):
                        self._rfile = io.BytesIO(raw_req)
                        self._wfile = io.BytesIO()

                    def makefile(self, mode, *args, **kwargs):
                        return self._rfile if "r" in mode else self._wfile

                    def sendall(self, data):
                        self._wfile.write(data)

                    def close(self):
                        pass

                def dispatch(method, path, payload=None, extra_headers=None):
                    body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else b""
                    hdrs = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1"]
                    if extra_headers:
                        hdrs.extend(extra_headers)
                    if payload is not None:
                        hdrs.append("Content-Type: application/json")
                        hdrs.append(f"Content-Length: {len(body_bytes)}")
                    req = ("\r\n".join(hdrs) + "\r\n\r\n").encode("utf-8") + body_bytes
                    sock = FakeSocket(req)
                    handler_cls(sock, ("127.0.0.1", 0), mock.MagicMock())
                    raw_resp = sock._wfile.getvalue()
                    head, _, body = raw_resp.partition(b"\r\n\r\n")
                    status = int(head.splitlines()[0].split()[1])
                    return status, head.decode("utf-8", errors="replace"), body

                # GET /api/runs
                st_code, _, raw_runs = dispatch("GET", "/api/runs")
                self.assertEqual(st_code, 200)
                runs_resp = json.loads(raw_runs.decode("utf-8"))
                self.assertEqual(runs_resp["total"], 2)

                # POST /api/runs/load loads archived run into session-1
                st_code, _, raw_load = dispatch("POST", "/api/runs/load", {"path": "runs/past-scratch-2w", "session_id": "session-1"})
                self.assertEqual(st_code, 200)
                loaded = json.loads(raw_load.decode("utf-8"))["session"]
                self.assertTrue(loaded["archived"])
                self.assertEqual(loaded["run_id"], "past-scratch-2w")
                self.assertEqual(loaded["model"], "PastModel")
                self.assertAlmostEqual(loaded["peak_prefill_tok_s"], 1800.0, delta=1.0)
                self.assertAlmostEqual(loaded["mean_prefill_tok_s"], 1200.0, delta=1.0)
                mc = next(a for a in loaded["agents"] if a["id"] == "medieval-castle")
                self.assertEqual(mc["status"], "done")
                self.assertEqual(mc["rendered_voxels"], 42000)
                self.assertTrue(mc["has_showcase"])
                self.assertTrue(loaded["postproc"]["artifacts"]["contact_sheet"])

                # Range request on showcase.mp4 returns 206 Partial Content
                st_code, head_txt, range_body = dispatch(
                    "GET",
                    "/preview/s/session-1/medieval-castle/showcase.mp4",
                    extra_headers=["Range: bytes=0-3"],
                )
                self.assertEqual(st_code, 206)
                self.assertEqual(range_body, b"0123")
                self.assertIn("Content-Range: bytes 0-3/16", head_txt)

                # /gallery/ serves index.html cleanly
                st_code, _, gal_body = dispatch("GET", "/gallery/")
                self.assertEqual(st_code, 200)
                self.assertIn(b"Gallery", gal_body)

                # Loading a run when active session is running opens a NEW session tab automatically
                hub.get_session("session-1").running = True
                st_code, _, raw_load2 = dispatch("POST", "/api/runs/load", {"path": "examples/demo-example-1w", "session_id": "session-1"})
                self.assertEqual(st_code, 200)
                loaded2 = json.loads(raw_load2.decode("utf-8"))["session"]
                self.assertNotEqual(loaded2["session_id"], "session-1")
                self.assertEqual(loaded2["run_id"], "demo-example-1w")
                hub.get_session("session-1").running = False
            finally:
                hub.close_all()

    def test_comparison_video_composer_and_http_api(self):
        import io
        import shutil
        import subprocess
        from unittest import mock
        import compare_video

        # Geometry & filtergraph checks for 2-up (top/bottom) and 4-up (2x2 grid)
        g2 = compare_video.resolve_geometry(2, "compact")
        self.assertEqual((g2["layout"], g2["out_w"], g2["out_h"], g2["crf"]), ("1x2", 1280, 1440, 24))
        g4 = compare_video.resolve_geometry(4, "compact")
        self.assertEqual((g4["layout"], g4["out_w"], g4["out_h"], g4["crf"]), ("2x2", 1920, 1080, 24))
        g4s = compare_video.resolve_geometry(4, "small")
        self.assertEqual((g4s["layout"], g4s["out_w"], g4s["out_h"], g4s["crf"]), ("2x2", 1280, 720, 27))
        g2h = compare_video.resolve_geometry(2, "high")
        self.assertEqual((g2h["layout"], g2h["out_w"], g2h["out_h"], g2h["level"]), ("1x2", 1920, 2160, "5.1"))

        with self.assertRaises(ValueError):
            compare_video.resolve_geometry(3, "compact")
        with self.assertRaises(ValueError):
            compare_video.sanitize_filename("../evil.mp4")
        with self.assertRaises(ValueError):
            compare_video.sanitize_filename("dir/evil.mp4")
        self.assertEqual(compare_video.sanitize_filename("my compare!"), "my-compare.mp4")

        fc2 = compare_video.build_filter_complex(2, 1280, 720)
        self.assertIn("vstack=inputs=2[v]", fc2)
        fc4 = compare_video.build_filter_complex(4, 960, 540)
        self.assertIn("[v0][v1]hstack=inputs=2[top]", fc4)
        self.assertIn("[v2][v3]hstack=inputs=2[bot]", fc4)
        self.assertIn("[top][bot]vstack=inputs=2[v]", fc4)

        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            return

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "worlds.json").write_text((catalog.ROOT / "worlds.json").read_text(encoding="utf-8"))

            colors = ["0x224488", "0x883322", "0x228844", "0x887722"]
            run_paths = []
            for idx, col in enumerate(colors, start=1):
                rdir = root / "runs" / f"run-{idx}"
                rdir.mkdir(parents=True)
                (rdir / "benchmark-stats.json").write_text(json.dumps({"model": f"Model-{idx}", "mode": "fixed-engine"}))
                reel = rdir / "highlight-reel.mp4"
                res = subprocess.run(
                    [
                        ffmpeg_bin, "-y", "-loglevel", "error",
                        "-f", "lavfi", "-i", f"color=c={col}:s=320x180:d=0.4:r=30",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                        str(reel),
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                run_paths.append(f"runs/run-{idx}")

            # Run without highlight-reel.mp4 for validation test
            no_reel = root / "runs" / "run-empty"
            no_reel.mkdir(parents=True)
            (no_reel / "benchmark-stats.json").write_text(json.dumps({"model": "EmptyModel"}))

            hub = arena.ArenaHub(root=root)
            try:
                # 2-up vertical compact render
                job2 = hub.start_comparison(run_paths[:2], preset="compact", filename="two-up-test", blocking=True)
                self.assertEqual(job2["status"], "done", job2)
                self.assertEqual(job2["layout"], "1x2")
                self.assertEqual((job2["width"], job2["height"]), (1280, 1440))
                self.assertEqual(job2["output_name"], "two-up-test.mp4")

                # 4-up 2x2 small render
                job4 = hub.start_comparison(run_paths, preset="small", filename="four-up-test.mp4", blocking=True)
                self.assertEqual(job4["status"], "done", job4)
                self.assertEqual(job4["layout"], "2x2")
                self.assertEqual((job4["width"], job4["height"]), (1280, 720))

                # HTTP API verification
                handler_cls = arena.make_handler(hub)

                class FakeSocket:
                    def __init__(self, raw_req: bytes):
                        self._rfile = io.BytesIO(raw_req)
                        self._wfile = io.BytesIO()

                    def makefile(self, mode, *args, **kwargs):
                        return self._rfile if "r" in mode else self._wfile

                    def sendall(self, data):
                        self._wfile.write(data)

                    def close(self):
                        pass

                def dispatch(method, path, payload=None, extra_headers=None):
                    body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else b""
                    hdrs = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1"]
                    if extra_headers:
                        hdrs.extend(extra_headers)
                    if payload is not None:
                        hdrs.append("Content-Type: application/json")
                        hdrs.append(f"Content-Length: {len(body_bytes)}")
                    req = ("\r\n".join(hdrs) + "\r\n\r\n").encode("utf-8") + body_bytes
                    sock = FakeSocket(req)
                    handler_cls(sock, ("127.0.0.1", 0), mock.MagicMock())
                    raw_resp = sock._wfile.getvalue()
                    head, _, body = raw_resp.partition(b"\r\n\r\n")
                    status = int(head.splitlines()[0].split()[1])
                    return status, head.decode("utf-8", errors="replace"), body

                # GET /api/comparisons lists both videos
                st, _, raw = dispatch("GET", "/api/comparisons")
                self.assertEqual(st, 200)
                listing = json.loads(raw.decode("utf-8"))
                names = {f["name"] for f in listing["files"]}
                self.assertEqual(names, {"two-up-test.mp4", "four-up-test.mp4"})
                self.assertEqual(len(listing["presets"]), 3)

                # Range request on /comparisons/two-up-test.mp4
                st, hdr, chunk = dispatch("GET", "/comparisons/two-up-test.mp4", extra_headers=["Range: bytes=0-15"])
                self.assertEqual(st, 206)
                self.assertEqual(len(chunk), 16)
                self.assertIn("Content-Range: bytes 0-15/", hdr)

                # Download mode adds Content-Disposition: attachment
                st, hdr, dl_bytes = dispatch("GET", "/comparisons/four-up-test.mp4?download=1")
                self.assertEqual(st, 200)
                self.assertIn('Content-Disposition: attachment; filename="four-up-test.mp4"', hdr)
                self.assertGreater(len(dl_bytes), 100)

                # Traversal rejected
                st, _, _ = dispatch("GET", "/comparisons/..%2Fworlds.json")
                self.assertEqual(st, 403)

                # Validation errors on POST /api/comparisons/create
                st, _, _ = dispatch("POST", "/api/comparisons/create", {"runs": run_paths[:3]})
                self.assertEqual(st, 400)
                st, _, _ = dispatch("POST", "/api/comparisons/create", {"runs": [run_paths[0], "runs/run-empty"]})
                self.assertEqual(st, 404)

                # DELETE /api/comparisons/two-up-test.mp4
                st, _, raw_del = dispatch("DELETE", "/api/comparisons/two-up-test.mp4")
                self.assertEqual(st, 200)
                after = json.loads(raw_del.decode("utf-8"))
                self.assertEqual([f["name"] for f in after["files"]], ["four-up-test.mp4"])
            finally:
                hub.close_all()

    def test_webxr_injection_and_routes(self):
        """Verify ?xr=1 in-memory injection (Voxel Forge + Three.js), /xr/voxel-xr.js, and /api/xr-info."""
        import io
        from unittest import mock
        vf_sample = b"<!doctype html><html><body><script>function drawScenePass(){} function buildPublicAPI(){ const api = {}; return api; }</script></body></html>"
        vf_out = arena.inject_webxr_html(vf_sample).decode("utf-8")
        self.assertIn("api._xr =", vf_out)
        self.assertIn('/xr/voxel-xr.js', vf_out)

        # Already-instrumented engine should not double-inject api._xr
        vf_twice = arena.inject_webxr_html(vf_out.encode("utf-8")).decode("utf-8")
        self.assertEqual(vf_twice.count("api._xr ="), 1)
        self.assertEqual(vf_twice.count("/xr/voxel-xr.js"), 1)

        three_sample = b"<!doctype html><html><body><script type=\"module\">const renderer = new THREE.WebGLRenderer(); const render = t => { composer.render(); }; const start = () => {};</script></body></html>"
        three_out = arena.inject_webxr_html(three_sample).decode("utf-8")
        self.assertIn("window.__XR_THREE__", three_out)
        self.assertIn("renderer.xr && renderer.xr.isPresenting", three_out)
        self.assertIn("/xr/voxel-xr.js", three_out)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "worlds.json").write_text((arena.ROOT / "worlds.json").read_text(encoding="utf-8"), encoding="utf-8")
            (root / "alpine-village").mkdir()
            (root / "alpine-village" / "index.html").write_bytes(three_sample)
            hub = arena.ArenaHub(root)
            try:
                handler_cls = arena.make_handler(hub)

                class FakeSocket:
                    def __init__(self, raw_req: bytes):
                        self._rfile = io.BytesIO(raw_req)
                        self._wfile = io.BytesIO()

                    def makefile(self, mode, *args, **kwargs):
                        return self._rfile if "r" in mode else self._wfile

                    def sendall(self, data):
                        self._wfile.write(data)

                    def close(self):
                        pass

                def dispatch(path):
                    req = f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("utf-8")
                    sock = FakeSocket(req)
                    srv = mock.MagicMock()
                    srv.server_port = 8765
                    srv.server_address = ("127.0.0.1", 8765)
                    srv.xr_info = None
                    handler_cls(sock, ("127.0.0.1", 0), srv)
                    raw_resp = sock._wfile.getvalue()
                    head, _, body = raw_resp.partition(b"\r\n\r\n")
                    status = int(head.splitlines()[0].split()[1])
                    return status, body

                st, js_body = dispatch("/xr/voxel-xr.js")
                self.assertEqual(st, 200)
                self.assertIn(b"__VOXEL_XR_LOADED__", js_body)

                st, info_body = dispatch("/api/xr-info")
                self.assertEqual(st, 200)
                info = json.loads(info_body.decode("utf-8"))
                self.assertIn("lan_gallery_url", info)
                self.assertIn("launch_cmd", info)

                # Plain request leaves HTML untouched; ?xr=1 injects WebXR
                st, plain = dispatch("/gallery/alpine-village/index.html")
                self.assertEqual(st, 200)
                self.assertNotIn(b"/xr/voxel-xr.js", plain)

                st, xr_html = dispatch("/gallery/alpine-village/index.html?xr=1")
                self.assertEqual(st, 200)
                self.assertIn(b"/xr/voxel-xr.js", xr_html)
                self.assertIn(b"window.__XR_THREE__", xr_html)

                # Read-only XR sidecar handler enforces strict allowlist
                ro_cls = arena.make_handler(hub, read_only_xr=True)

                def dispatch_ro(method, path):
                    req = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("utf-8")
                    sock = FakeSocket(req)
                    srv = mock.MagicMock()
                    srv.server_port = 8766
                    srv.server_address = ("0.0.0.0", 8766)
                    srv.xr_info = {"ready_for_headset": True, "read_only_sidecar": True}
                    ro_cls(sock, ("192.168.1.50", 0), srv)
                    raw_resp = sock._wfile.getvalue()
                    head, _, body = raw_resp.partition(b"\r\n\r\n")
                    status = int(head.splitlines()[0].split()[1])
                    return status, head.decode("utf-8", errors="replace"), body

                st, hdr, _ = dispatch_ro("GET", "/")
                self.assertEqual(st, 302)
                self.assertIn("Location: /gallery/", hdr)
                st, _, _ = dispatch_ro("GET", "/gallery/alpine-village/index.html?xr=1")
                self.assertEqual(st, 200)
                st, _, _ = dispatch_ro("GET", "/xr/voxel-xr.js")
                self.assertEqual(st, 200)
                st, _, _ = dispatch_ro("GET", "/api/xr-info")
                self.assertEqual(st, 200)
                # Control/mutation endpoints must be forbidden on the LAN sidecar
                st, _, _ = dispatch_ro("GET", "/api/config")
                self.assertEqual(st, 403)
                st, _, _ = dispatch_ro("GET", "/api/sessions")
                self.assertEqual(st, 403)
                st, _, _ = dispatch_ro("POST", "/api/start")
                self.assertEqual(st, 403)
                st, _, _ = dispatch_ro("DELETE", "/api/sessions/session-1")
                self.assertEqual(st, 403)
            finally:
                hub.close_all()

    def test_export_model_stealth_alias_across_pipeline_and_api(self):
        import io
        from unittest import mock
        from PIL import Image
        import build as build_mod
        import film as film_mod
        import judge as judge_mod
        import sheet as sheet_mod
        import stats as stats_mod

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "worlds.json").write_text((catalog.ROOT / "worlds.json").read_text(encoding="utf-8"))

            # 1. prepare_run stores real model + export_model, and START.md uses export_model (no stealth leak)
            run_dir = prepare_run.prepare(
                "stealth-run-1w",
                "internal-secret-v9",
                worlds_count=1,
                parallel=1,
                mode="fixed-engine",
                dest_root=root / "runs",
                export_model="Stealth-Alpha",
            )
            run_cfg = json.loads((run_dir / "tools" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(run_cfg["model"], "internal-secret-v9")
            self.assertEqual(run_cfg["export_model"], "Stealth-Alpha")
            self.assertEqual(catalog.resolve_export_model(run_cfg), "Stealth-Alpha")
            start_md = (run_dir / "START.md").read_text(encoding="utf-8")
            self.assertNotIn("internal-secret-v9", start_md)

            # 2. build.py embeds export_model into %%MODEL_BADGE%%, never leaking real model
            (run_dir / "src" / "medieval-castle.js").write_text("window.ART = {};\n", encoding="utf-8")
            orig_root = build_mod.root
            try:
                build_mod.root = run_dir
                build_mod.build(quiet=True)
            finally:
                build_mod.root = orig_root
            built_html = (run_dir / "medieval-castle" / "index.html").read_text(encoding="utf-8")
            self.assertIn("Stealth-Alpha", built_html)
            self.assertNotIn("internal-secret-v9", built_html)

            # 3. stats.py preserves both model & export_model; sheet.py, film.py & judge.py use export_model
            stats_obj = stats_mod.compile_stats(root=run_dir)
            self.assertEqual(stats_obj["model"], "internal-secret-v9")
            self.assertEqual(stats_obj["export_model"], "Stealth-Alpha")

            heroes_dir = run_dir / ".captures" / "heroes"
            heroes_dir.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (640, 360), (40, 60, 90)).save(heroes_dir / "medieval-castle.png")
            out_sheet = sheet_mod.render_sheet(
                stats_path=run_dir / "benchmark-stats.json",
                heroes_dir=heroes_dir,
                out_path=run_dir / "contact-sheet.png",
                width=1920,
            )
            self.assertTrue(out_sheet.is_file())

            opts = film_mod.scene_opts(stats_obj["scenes"][0], stats_obj, root=run_dir)
            self.assertEqual(opts["model"], "Stealth-Alpha")

            entry = judge_mod.inspect_run_dir(run_dir, "runs/stealth-run-1w")
            self.assertEqual(entry["label"], "Stealth-Alpha")

            # 4. ArenaHub + HTTP API: load run, inspect export_model, live update via POST /api/export-model
            hub = arena.ArenaHub(root=root)
            try:
                handler_cls = arena.make_handler(hub)

                class FakeSocket:
                    def __init__(self, raw_req: bytes):
                        self._rfile = io.BytesIO(raw_req)
                        self._wfile = io.BytesIO()

                    def makefile(self, mode, *args, **kwargs):
                        return self._rfile if "r" in mode else self._wfile

                    def sendall(self, data):
                        self._wfile.write(data)

                    def close(self):
                        pass

                def dispatch(method, path, payload=None):
                    body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else b""
                    hdrs = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1"]
                    if payload is not None:
                        hdrs.append("Content-Type: application/json")
                        hdrs.append(f"Content-Length: {len(body_bytes)}")
                    req = ("\r\n".join(hdrs) + "\r\n\r\n").encode("utf-8") + body_bytes
                    sock = FakeSocket(req)
                    handler_cls(sock, ("127.0.0.1", 0), mock.MagicMock())
                    raw_resp = sock._wfile.getvalue()
                    head, _, body = raw_resp.partition(b"\r\n\r\n")
                    status = int(head.splitlines()[0].split()[1])
                    return status, body

                st, raw = dispatch("GET", "/api/runs")
                self.assertEqual(st, 200)
                runs = json.loads(raw.decode("utf-8"))["runs"]
                self.assertEqual(runs[0]["model"], "internal-secret-v9")
                self.assertEqual(runs[0]["export_model"], "Stealth-Alpha")
                self.assertEqual(runs[0]["display_model"], "Stealth-Alpha")

                st, raw = dispatch("POST", "/api/runs/load", {"path": "runs/stealth-run-1w", "session_id": "session-1"})
                self.assertEqual(st, 200)
                loaded = json.loads(raw.decode("utf-8"))["session"]
                self.assertEqual(loaded["model"], "internal-secret-v9")
                self.assertEqual(loaded["export_model"], "Stealth-Alpha")

                # Update export_model live and verify run.json is updated
                st, raw = dispatch("POST", "/api/export-model", {"session_id": "session-1", "export_model": "Mystery-Nova"})
                self.assertEqual(st, 200)
                updated = json.loads(raw.decode("utf-8"))
                self.assertEqual(updated["export_model"], "Mystery-Nova")
                self.assertEqual(updated["display_model"], "Mystery-Nova")
                cfg_after = json.loads((run_dir / "tools" / "run.json").read_text(encoding="utf-8"))
                self.assertEqual(cfg_after["model"], "internal-secret-v9")
                self.assertEqual(cfg_after["export_model"], "Mystery-Nova")

                # Clear export_model reverts to real model
                st, raw = dispatch("POST", "/api/export-model", {"session_id": "session-1", "export_model": ""})
                self.assertEqual(st, 200)
                cleared = json.loads(raw.decode("utf-8"))
                self.assertEqual(cleared["export_model"], "")
                self.assertEqual(cleared["display_model"], "internal-secret-v9")
                cfg_cleared = json.loads((run_dir / "tools" / "run.json").read_text(encoding="utf-8"))
                self.assertNotIn("export_model", cfg_cleared)
            finally:
                hub.close_all()

    def test_transient_timeout_auto_retry_fresh_rotation_and_manual_retry(self):
        import io
        import sys
        import time
        from unittest import mock

        # 1. Classifier accuracy
        self.assertTrue(arena.is_transient_agent_error("Request timed out.: This operation was aborted (20)"))
        self.assertTrue(arena.is_timeout_agent_error("Request timed out.: This operation was aborted (20)"))
        self.assertTrue(arena.is_transient_agent_error("Request timed out.: Connect Timeout Error (UND_ERR_CONNECT_TIMEOUT)"))
        self.assertTrue(arena.is_transient_agent_error("Connection error.: connect ECONNREFUSED 100.123.40.124:8000"))
        self.assertTrue(arena.is_transient_agent_error("Stream ended without finish_reason"))
        self.assertTrue(arena.is_transient_agent_error("503 Service Unavailable"))
        self.assertFalse(arena.is_transient_agent_error('403: {"code":403,"message":"model not allowed: stealth model"}'))
        self.assertFalse(arena.is_transient_agent_error('400 "vision is disabled; start server with --vision"'))
        self.assertFalse(arena.is_transient_agent_error("401 Unauthorized"))
        self.assertFalse(arena.is_transient_agent_error("missing deliverable (src/medieval-castle.js)"))

        # 2. Auto-retry recovers from Request timed out.: This operation was aborted (20)
        #    AND rotates to a fresh Pi session ID when saved JSONL exceeds threshold
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "src").mkdir()
            (run_dir / "src" / "jungle-temple.js").write_text("// partial scene\n", encoding="utf-8")
            sess_dir = run_dir / ".captures" / "agents" / "jungle-temple" / "pi-sessions"
            sess_dir.mkdir(parents=True)
            # Simulate a bloated JSONL session (> threshold)
            (sess_dir / "2026-12-21_jungle-temple.jsonl").write_bytes(b"x" * 2048)

            mgr = arena.ArenaManager(root=run_dir)
            try:
                mgr.backend = "pi"
                mgr.mode = "studio"
                mgr.run_dir = run_dir
                mgr.max_retries = 3
                mgr.retry_backoff_base_s = 0.01
                mgr.retry_backoff_max_s = 0.02
                mgr.retry_fresh_session_bytes = 1024  # trigger fresh-session rotation

                slot = arena.AgentSlot({"id": "jungle-temple", "index": "05", "title": "Jungle Temple"})
                slot.status = "coding"
                slot.started_mono = 1.0
                mgr.slots = [slot]
                mgr.slots_by_id = {slot.id: slot}

                seen_calls = []

                def fake_build_cmd(backend, prompt, world, rdir, model="", **kwargs):
                    seen_calls.append({"prompt": prompt, "session_id": kwargs.get("session_id")})
                    if len(seen_calls) == 1:
                        script = (
                            "import json; "
                            "print(json.dumps({'type': 'message_start', 'message': {'role': 'assistant'}})); "
                            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'error', "
                            "'errorMessage': 'Request timed out.: This operation was aborted (20)', "
                            "'usage': {'output': 0, 'input': 0, 'cacheRead': 0}}}))"
                        )
                    else:
                        script = (
                            "import json; "
                            "print(json.dumps({'type': 'message_start', 'message': {'role': 'assistant'}})); "
                            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop', "
                            "'usage': {'output': 240, 'input': 500, 'cacheRead': 0}}}))"
                        )
                    return [sys.executable, "-c", script]

                with mock.patch.object(arena, "build_command", side_effect=fake_build_cmd):
                    mgr._run_subprocess_slot(slot)

                self.assertEqual(slot.status, "done")
                self.assertEqual(slot.error, "")
                self.assertEqual(slot.retry_count, 1)
                self.assertEqual(len(seen_calls), 2)
                self.assertEqual(seen_calls[0]["session_id"], "jungle-temple")
                self.assertEqual(seen_calls[1]["session_id"], "jungle-temple-r1")
                self.assertIn("existing files on disk", seen_calls[1]["prompt"])
                self.assertTrue(any("[retry 1/3]" in ln and "fresh compact context" in ln for ln in slot.logs))
            finally:
                mgr.close()

        # 3. Non-retryable 403 error fails immediately on attempt 1 (zero retries)
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "src").mkdir()
            mgr = arena.ArenaManager(root=run_dir)
            try:
                mgr.backend = "pi"
                mgr.mode = "fixed-engine"
                mgr.run_dir = run_dir
                mgr.max_retries = 3
                mgr.retry_backoff_base_s = 0.01
                slot = arena.AgentSlot({"id": "pirate-cove", "index": "04", "title": "Pirate Cove"})
                slot.status = "coding"
                slot.started_mono = 1.0
                mgr.slots = [slot]
                mgr.slots_by_id = {slot.id: slot}
                calls = []

                def fake_403(*args, **kwargs):
                    calls.append(1)
                    script = (
                        "import json; "
                        "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'error', "
                        "'errorMessage': '403: {\"code\":403,\"message\":\"model not allowed\"}', "
                        "'usage': {'output': 0, 'input': 0, 'cacheRead': 0}}}))"
                    )
                    return [sys.executable, "-c", script]

                with mock.patch.object(arena, "build_command", side_effect=fake_403):
                    mgr._run_subprocess_slot(slot)
                self.assertEqual(len(calls), 1)
                self.assertEqual(slot.status, "error")
                self.assertEqual(slot.retry_count, 0)
            finally:
                mgr.close()

        # 4. Manual POST /api/retry re-queues an errored agent and runs it to done
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "worlds.json").write_text((catalog.ROOT / "worlds.json").read_text(encoding="utf-8"))
            run_dir = root / "runs" / "retry-test"
            (run_dir / "src").mkdir(parents=True)
            (run_dir / "src" / "medieval-castle.js").write_text("// existing\n", encoding="utf-8")

            hub = arena.ArenaHub(root=root)
            try:
                sess = hub.get_session("session-1")
                sess.backend = "pi"
                sess.mode = "fixed-engine"
                sess.run_id = "retry-test"
                sess.run_dir = run_dir
                sess.running = False
                sess.auto_finalize = False
                slot = arena.AgentSlot({"id": "medieval-castle", "index": "01", "title": "Medieval Castle"})
                slot.status = "error"
                slot.error = "Request timed out.: This operation was aborted (20)"
                sess.slots = [slot]
                sess.slots_by_id = {slot.id: slot}

                ok_script = (
                    "import json; "
                    "print(json.dumps({'type': 'message_start', 'message': {'role': 'assistant'}})); "
                    "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop', "
                    "'usage': {'output': 120, 'input': 200, 'cacheRead': 0}}}))"
                )
                handler_cls = arena.make_handler(hub)

                class FakeSocket:
                    def __init__(self, raw_req: bytes):
                        self._rfile = io.BytesIO(raw_req)
                        self._wfile = io.BytesIO()
                    def makefile(self, mode, *args, **kwargs):
                        return self._rfile if "r" in mode else self._wfile
                    def sendall(self, data):
                        self._wfile.write(data)
                    def close(self):
                        pass

                with mock.patch.object(arena, "build_command", return_value=[sys.executable, "-c", ok_script]):
                    body_bytes = json.dumps({"session_id": "session-1", "world_id": "medieval-castle", "fresh_session": True}).encode("utf-8")
                    req = (
                        f"POST /api/retry HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(body_bytes)}\r\n\r\n"
                    ).encode("utf-8") + body_bytes
                    sock = FakeSocket(req)
                    handler_cls(sock, ("127.0.0.1", 0), mock.MagicMock())
                    raw_resp = sock._wfile.getvalue()
                    head, _, _ = raw_resp.partition(b"\r\n\r\n")
                    self.assertEqual(int(head.splitlines()[0].split()[1]), 200)

                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline and slot.status != "done":
                        time.sleep(0.05)
                self.assertEqual(slot.status, "done")
                self.assertEqual(slot.session_gen, 1)
            finally:
                hub.close_all()

        # 5. stopReason="length" mid-thought with missing deliverable auto-continues, steps thinking down (max->high), and succeeds
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "src").mkdir()
            mgr = arena.ArenaManager(root=run_dir)
            try:
                mgr.backend = "pi"
                mgr.mode = "studio"
                mgr.run_dir = run_dir
                mgr.thinking = "max"
                mgr.max_retries = 2
                mgr.retry_backoff_base_s = 0.01
                slot = arena.AgentSlot({"id": "ancient-library", "index": "21", "title": "Ancient Library"})
                slot.status = "coding"
                slot.started_mono = 1.0
                mgr.slots = [slot]
                mgr.slots_by_id = {slot.id: slot}

                seen = []

                def fake_length_then_write(backend, prompt, world, rdir, model="", **kwargs):
                    seen.append({"prompt": prompt, "thinking": kwargs.get("thinking")})
                    if len(seen) == 1:
                        script = (
                            "import json; "
                            "print(json.dumps({'type': 'message_start', 'message': {'role': 'assistant'}})); "
                            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'length', "
                            "'usage': {'output': 32768, 'input': 8000, 'cacheRead': 0}}}))"
                        )
                    else:
                        target = str((run_dir / "src" / "ancient-library.js").resolve())
                        script = (
                            "import json, pathlib; "
                            f"pathlib.Path({target!r}).write_text('window.ART = {{}};\\n'); "
                            "print(json.dumps({'type': 'message_start', 'message': {'role': 'assistant'}})); "
                            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop', "
                            "'usage': {'output': 1200, 'input': 2000, 'cacheRead': 0}}}))"
                        )
                    return [sys.executable, "-c", script]

                with mock.patch.object(arena, "build_command", side_effect=fake_length_then_write):
                    mgr._run_subprocess_slot(slot)

                self.assertEqual(slot.status, "done")
                self.assertEqual(slot.retry_count, 1)
                self.assertEqual(len(seen), 2)
                self.assertEqual(seen[0]["thinking"], "max")
                self.assertEqual(seen[1]["thinking"], "high")
                self.assertIn("stopReason=length", seen[1]["prompt"])
                self.assertTrue(any("thinking max->high" in ln for ln in slot.logs))
            finally:
                mgr.close()

    def test_connection_endpoint_and_per_pane_session_test(self):
        import io
        import sys
        from unittest import mock

        # 1. Demo backend succeeds immediately
        res_demo = arena.test_engine_connection(backend="demo")
        self.assertTrue(res_demo["ok"])
        self.assertIn("PONG", res_demo["reply"])
        self.assertGreaterEqual(res_demo["latency_ms"], 1)

        # 2. Unsupported backend raises ValueError
        with self.assertRaises(ValueError):
            arena.test_engine_connection(backend="bogus-cli")

        # 3. Missing pi CLI returns graceful exit_code=127 error
        with mock.patch.object(arena.shutil, "which", return_value=None):
            res_missing = arena.test_engine_connection(backend="pi", model="test-model")
        self.assertFalse(res_missing["ok"])
        self.assertEqual(res_missing["exit_code"], 127)
        self.assertIn("not found on PATH", res_missing["error"])

        # 4. Invalid thinking level returns graceful error before spawning CLI
        with mock.patch.object(arena.shutil, "which", return_value="/usr/local/bin/pi"):
            res_think = arena.test_engine_connection(backend="pi", thinking="extreme")
        self.assertFalse(res_think["ok"])
        self.assertEqual(res_think["exit_code"], 2)
        self.assertIn("Unsupported thinking level", res_think["error"])

        # 5. Pi message_end API error (even with exit code 0) is reported as ok=False
        err_script = (
            "import json; "
            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'error', "
            "'errorMessage': '500 \"engine submit failed (rc=-6)\"', 'usage': {'output': 0, 'input': 0}}}))"
        )
        with mock.patch.object(arena.shutil, "which", return_value="/usr/local/bin/pi"), \
             mock.patch.object(arena, "build_command", return_value=[sys.executable, "-c", err_script]):
            res_err = arena.test_engine_connection(
                backend="pi",
                model="deepseek-v4.1-flash",
                provider="dgx1-tailscale",
                thinking="high",
            )
        self.assertFalse(res_err["ok"])
        self.assertIn("engine submit failed (rc=-6)", res_err["error"])

        # 6. Pi clean PONG reply with usage returns ok=True
        ok_script = (
            "import json; "
            "print(json.dumps({'type': 'message_update', 'assistantMessageEvent': {'type': 'text_delta', 'delta': 'PONG'}})); "
            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop', "
            "'usage': {'output': 1, 'input': 18, 'cacheRead': 0}}}))"
        )
        with mock.patch.object(arena.shutil, "which", return_value="/usr/local/bin/pi"), \
             mock.patch.object(arena, "build_command", return_value=[sys.executable, "-c", ok_script]):
            res_ok = arena.test_engine_connection(
                backend="pi",
                model="deepseek-v4.1-flash",
                provider="dgx1-tailscale",
                thinking="high",
                sampling={"temperature": 1.0, "top_p": 0.95},
            )
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["reply"], "PONG")
        self.assertEqual(res_ok["usage"]["output"], 1)

        # 7. HTTP POST /api/test-connection (200 ok for demo, 400 for invalid backend)
        with tempfile.TemporaryDirectory() as tmp:
            hub = arena.ArenaHub(root=Path(tmp))
            try:
                handler_cls = arena.make_handler(hub)

                class FakeSocket:
                    def __init__(self, raw_req: bytes):
                        self._rfile = io.BytesIO(raw_req)
                        self._wfile = io.BytesIO()
                    def makefile(self, mode, *args, **kwargs):
                        return self._rfile if "r" in mode else self._wfile
                    def sendall(self, data):
                        self._wfile.write(data)
                    def close(self):
                        pass

                def post_json(path, payload):
                    body_bytes = json.dumps(payload).encode("utf-8")
                    req = (
                        f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(body_bytes)}\r\n\r\n"
                    ).encode("utf-8") + body_bytes
                    sock = FakeSocket(req)
                    handler_cls(sock, ("127.0.0.1", 0), mock.MagicMock())
                    raw_resp = sock._wfile.getvalue()
                    head, _, body = raw_resp.partition(b"\r\n\r\n")
                    return int(head.splitlines()[0].split()[1]), json.loads(body.decode("utf-8"))

                status, data = post_json("/api/test-connection", {"backend": "demo"})
                self.assertEqual(status, 200)
                self.assertTrue(data["ok"])
                self.assertIn("PONG", data["reply"])

                status_bad, data_bad = post_json("/api/test-connection", {"backend": "invalid-xyz"})
                self.assertEqual(status_bad, 400)
                self.assertFalse(data_bad["ok"])
            finally:
                hub.close_all()

        # 8. Mission Control HTML contains per-pane/session test & inline 3D preview controls
        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertIn('id="testSessionBtn"', html_txt)
        self.assertIn('class="pane-test-btn"', html_txt)
        self.assertIn("/api/test-connection", html_txt)
        self.assertIn('id="toggleAll3DBtn"', html_txt)
        self.assertIn('id="syncReplay3DBtn"', html_txt)
        self.assertIn('class="pane-view-toggle"', html_txt)
        self.assertIn("Logs All", html_txt)
        self.assertIn("3D Preview All", html_txt)
        self.assertIn("ui_updated", html_txt)
        self.assertIn("knownServerBootId", html_txt)

        # 9. Auto-reload helpers & start.sh flags
        watch_snap = arena._collect_reload_watch_snapshot(arena.ROOT)
        self.assertIn("tools/arena.py", watch_snap)
        self.assertIn("worlds.json", watch_snap)
        self.assertEqual(arena._strip_open_flag(["--reload", "--open", "--port", "8765"]), ["--reload", "--port", "8765"])
        self.assertIsNone(arena._validate_changed_python_files(arena.ROOT, ["tools/arena.py"]))
        self.assertGreater(arena._ui_asset_mtime(), 0)
        self.assertTrue(arena.SERVER_BOOT_ID)
        with tempfile.TemporaryDirectory() as tmp_rel:
            bad_py = Path(tmp_rel) / "broken.py"
            bad_py.write_text("def oops(:\n  pass\n", encoding="utf-8")
            self.assertIsNotNone(arena._validate_changed_python_files(Path(tmp_rel), ["broken.py"]))
        start_sh = (arena.ROOT / "start.sh").read_text(encoding="utf-8")
        self.assertIn("--reload", start_sh)
        self.assertIn("--no-reload", start_sh)

    def test_animation_track_custom_prompts_motion_and_multi_engine(self):
        import verify as verify_mod
        from PIL import Image, ImageDraw

        # 1. Catalog keeps 24 canonical art worlds AND includes animation scenarios
        cat = catalog.load_catalog(catalog.ROOT)
        self.assertEqual(len(cat["worlds"]), 24)
        self.assertTrue(any(a["id"] == "soccer-super-goal" and a["kind"] == "animation" for a in cat["animations"]))

        # 2. prepare_run with track="animation" + mode="fixed-engine" copies src-anim/ engine
        with tempfile.TemporaryDirectory() as tmp:
            dest_anim = prepare_run.prepare(
                "anim-soccer-2",
                "Test Model",
                worlds_count=2,
                parallel=2,
                mode="fixed-engine",
                track="animation",
                dest_root=tmp,
            )
            cfg_anim = catalog.load_run_config(dest_anim)
            self.assertEqual(cfg_anim["track"], "animation")
            self.assertEqual(cfg_anim["kind"], "animation")
            self.assertEqual(cfg_anim["worlds"], ["soccer-super-goal-1", "soccer-super-goal-2"])
            self.assertEqual(
                (dest_anim / "src" / "engine.js").read_bytes(),
                (catalog.ROOT / "src-anim" / "engine.js").read_bytes(),
            )
            self.assertTrue((dest_anim / "soccer-super-goal-1" / "prompt.md").is_file())
            self.assertIn("soccer player dribbling", (dest_anim / "soccer-super-goal-1" / "prompt.md").read_text(encoding="utf-8"))
            rt_anim = catalog.active_worlds(dest_anim)
            self.assertEqual([w["id"] for w in rt_anim], ["soccer-super-goal-1", "soccer-super-goal-2"])
            self.assertTrue(all(catalog.is_animation_world(w, cfg_anim) for w in rt_anim))

            # 3. prepare_run with custom prompt (animation kind) writes prompt.md and round-trips active_worlds
            custom_text = "Create a voxel animation of a samurai leaping across moonlit rooftops."
            dest_custom = prepare_run.prepare(
                "custom-samurai-2",
                "Test Model",
                worlds_count=2,
                parallel=2,
                mode="scratch",
                track="custom",
                custom_prompt=custom_text,
                custom_title="Samurai Rooftop Duel",
                custom_kind="animation",
                dest_root=tmp,
            )
            cfg_custom = catalog.load_run_config(dest_custom)
            self.assertEqual(cfg_custom["track"], "custom")
            self.assertEqual(cfg_custom["kind"], "animation")
            self.assertEqual(cfg_custom["custom_prompt"], custom_text)
            self.assertEqual(cfg_custom["worlds"], ["samurai-rooftop-duel-1", "samurai-rooftop-duel-2"])
            self.assertIn(custom_text, (dest_custom / "samurai-rooftop-duel-1" / "prompt.md").read_text(encoding="utf-8"))
            rt_custom = catalog.active_worlds(dest_custom)
            self.assertEqual([w["id"] for w in rt_custom], ["samurai-rooftop-duel-1", "samurai-rooftop-duel-2"])
            self.assertTrue(all(w.get("custom") for w in rt_custom))
            self.assertEqual(rt_custom[0]["prompt"], custom_text)

        # 4. Motion frame verification distinguishes static vs animated frames
        base_img = Image.new("RGB", (64, 64), (12, 24, 48))
        static_res = verify_mod.measure_motion_frames([base_img, base_img.copy(), base_img.copy()])
        self.assertFalse(static_res["animated"])
        moving_frames = []
        for i in range(4):
            im = Image.new("RGB", (64, 64), (12, 24, 48))
            draw = ImageDraw.Draw(im)
            draw.rectangle([4 + i * 14, 16, 20 + i * 14, 48], fill=(245, 205, 126))
            moving_frames.append(im)
        moving_res = verify_mod.measure_motion_frames(moving_frames)
        self.assertTrue(moving_res["animated"])

        # 5. Multi-engine command builder supports pi, codex, claude, agy, gemini
        world_stub = {"id": "soccer-super-goal", "title": "Soccer Super Goal", "kind": "animation"}
        for bk, expected_bin in (("pi", "pi"), ("codex", "codex"), ("claude", "claude"), ("agy", "agy"), ("gemini", "gemini")):
            cmd = arena.build_command(bk, "test prompt", world_stub, catalog.ROOT, model="test-m", thinking="high")
            self.assertEqual(cmd[0], expected_bin)
            if bk == "codex":
                self.assertNotIn("--trust", cmd)

        # Codex JSONL events & stdin stderr banner parsing
        self.assertEqual(
            arena.parse_stream_event("Reading additional input from stdin. Close stdin to start the turn.", json_only=True)["kind"],
            "ignore",
        )
        ev_ts = arena.parse_stream_event('{"type":"turn.started"}', json_only=True)
        self.assertEqual(ev_ts["kind"], "turn_start")
        ev_msg = arena.parse_stream_event(
            '{"type":"item.completed","item":{"id":"item_0","type":"agent_message","text":"PONG"}}',
            json_only=True,
        )
        self.assertEqual(ev_msg["kind"], "delta")
        self.assertEqual(ev_msg["text"].strip(), "PONG")
        ev_cmd = arena.parse_stream_event(
            '{"type":"item.started","item":{"id":"item_1","type":"command_execution","command":"ls -la"}}',
            json_only=True,
        )
        self.assertEqual(ev_cmd["kind"], "log")
        self.assertIn("ls -la", ev_cmd["text"])
        ev_usage = arena.parse_stream_event(
            '{"type":"turn.completed","usage":{"input_tokens":17651,"cached_input_tokens":11008,"output_tokens":6}}',
            json_only=True,
        )
        self.assertEqual(ev_usage["kind"], "usage")
        self.assertEqual(ev_usage["usage"], {"output": 6, "input": 6643, "cache": 11008})

        # 6. ArenaManager demo runs work for both animation track and custom prompt track
        mgr = arena.ArenaManager(root=catalog.ROOT)
        try:
            snap_anim = mgr.start_run({"count": 2, "parallel": 2, "backend": "demo", "mode": "fixed-engine", "track": "animation", "model": "Demo Anim"})
            self.assertEqual(snap_anim["track"], "animation")
            self.assertEqual([a["id"] for a in snap_anim["agents"]], ["soccer-super-goal-1", "soccer-super-goal-2"])
            mgr.stop_all()

            snap_custom = mgr.start_run({
                "count": 2,
                "parallel": 2,
                "backend": "demo",
                "mode": "scratch",
                "track": "custom",
                "custom_prompt": "Create a voxel neon dragon flying around a crystal tower.",
                "custom_title": "Neon Dragon Tower",
                "custom_kind": "animation",
                "model": "Demo Custom",
            })
            self.assertEqual(snap_custom["track"], "custom")
            self.assertEqual([a["id"] for a in snap_custom["agents"]], ["neon-dragon-tower-1", "neon-dragon-tower-2"])
        finally:
            mgr.close()

    def test_delete_local_run_api_and_safety_guards(self):
        import io
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs_dir = root / "runs"
            ex_dir = root / "examples"
            run_a = runs_dir / "arena-test-delete-1"
            (run_a / "tools").mkdir(parents=True)
            (run_a / "tools" / "run.json").write_text(
                json.dumps({"run": "arena-test-delete-1", "model": "Test", "mode": "scratch", "worlds": ["medieval-castle"]}),
                encoding="utf-8",
            )
            (run_a / "medieval-castle").mkdir(parents=True)
            (run_a / "medieval-castle" / "index.html").write_text("<html></html>", encoding="utf-8")
            (runs_dir / "index.json").write_text(
                json.dumps({"runs": [{"id": "arena-test-delete-1", "path": "runs/arena-test-delete-1"}, {"id": "other", "path": "runs/other"}]}),
                encoding="utf-8",
            )
            ex_run = ex_dir / "curated-demo"
            (ex_run / "tools").mkdir(parents=True)
            (ex_run / "tools" / "run.json").write_text(json.dumps({"run": "curated-demo"}), encoding="utf-8")

            hub = arena.ArenaHub(root=root)
            try:
                handler_cls = arena.make_handler(hub)

                class FakeSocket:
                    def __init__(self, raw_req: bytes):
                        self._rfile = io.BytesIO(raw_req)
                        self._wfile = io.BytesIO()
                    def makefile(self, mode, *args, **kwargs):
                        return self._rfile if "r" in mode else self._wfile
                    def sendall(self, data):
                        self._wfile.write(data)
                    def close(self):
                        pass

                def post_json(path, payload):
                    body_bytes = json.dumps(payload).encode("utf-8")
                    req = (
                        f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(body_bytes)}\r\n\r\n"
                    ).encode("utf-8") + body_bytes
                    sock = FakeSocket(req)
                    handler_cls(sock, ("127.0.0.1", 0), mock.MagicMock())
                    raw_resp = sock._wfile.getvalue()
                    head, _, body = raw_resp.partition(b"\r\n\r\n")
                    return int(head.splitlines()[0].split()[1]), json.loads(body.decode("utf-8"))

                # 1. Refuses deleting curated examples/
                st_ex, data_ex = post_json("/api/runs/delete", {"path": "examples/curated-demo"})
                self.assertEqual(st_ex, 400)
                self.assertTrue(ex_run.exists())

                # 2. Refuses path traversal
                st_trav, _ = post_json("/api/runs/delete", {"path": "../runs/arena-test-delete-1"})
                self.assertEqual(st_trav, 400)
                self.assertTrue(run_a.exists())

                # 3. Refuses deleting an actively running run (409 Conflict)
                sess = hub.get_session()
                sess.run_dir = run_a
                sess.running = True
                st_busy, data_busy = post_json("/api/runs/delete", {"path": "runs/arena-test-delete-1"})
                self.assertEqual(st_busy, 409)
                self.assertIn("actively running", data_busy["error"])
                self.assertTrue(run_a.exists())

                # 4. Deletes idle run cleanly, clears idle session reviewing it, and prunes runs/index.json
                sess.running = False
                st_ok, data_ok = post_json("/api/runs/delete", {"path": "runs/arena-test-delete-1"})
                self.assertEqual(st_ok, 200)
                self.assertTrue(data_ok["ok"])
                self.assertEqual(data_ok["deleted"], "runs/arena-test-delete-1")
                self.assertIn(sess.session_id, data_ok["cleared_sessions"])
                self.assertFalse(run_a.exists())
                idx_after = json.loads((runs_dir / "index.json").read_text(encoding="utf-8"))
                self.assertEqual([r["id"] for r in idx_after["runs"]], ["other"])

                # 5. Deleting already-removed run returns 404
                st_404, _ = post_json("/api/runs/delete", {"path": "runs/arena-test-delete-1"})
                self.assertEqual(st_404, 404)
            finally:
                hub.close_all()

        # 6. UI includes Delete button and confirmation prompt
        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertIn("run-del-btn", html_txt)
        self.assertIn("/api/runs/delete", html_txt)
        self.assertIn("confirm(", html_txt)

    def test_per_pane_engine_model_and_studio_lead(self):
        # 1. catalog.select_worlds names same-world distinct-engine lanes cleanly
        all_w = catalog.all_catalog_worlds(catalog.load_catalog(catalog.ROOT))
        picked = catalog.select_worlds(
            all_w,
            select=[
                {"world": "medieval-castle", "backend": "codex", "model": "gpt-5.4", "thinking": "high"},
                {"world": "medieval-castle", "backend": "agy", "model": "gemini-3.1-pro", "thinking": "medium"},
            ],
            allow_duplicates=True,
        )
        self.assertEqual([w["id"] for w in picked], ["medieval-castle-codex", "medieval-castle-agy"])
        self.assertEqual([w["title"] for w in picked], ["Medieval Castle · Codex", "Medieval Castle · Agy"])
        self.assertEqual(picked[0]["backend"], "codex")
        self.assertEqual(picked[0]["model"], "gpt-5.4")
        self.assertEqual(picked[1]["backend"], "agy")
        self.assertEqual(picked[1]["model"], "gemini-3.1-pro")

        # 2. ArenaManager start_run preserves per-pane backend/model/provider/thinking and Studio Phase 0 lead override
        mgr = arena.ArenaManager(root=catalog.ROOT)
        try:
            snap = mgr.start_run(
                {
                    "count": 2,
                    "parallel": 2,
                    "backend": "multi",
                    "mode": "studio",
                    "lead": {"backend": "demo", "model": "lead-model-x", "thinking": "high"},
                    "worlds": [
                        {"world": "medieval-castle", "backend": "demo", "model": "lane-model-1", "thinking": "low"},
                        {"world": "pirate-cove", "backend": "demo", "model": "lane-model-2", "thinking": "xhigh"},
                    ],
                }
            )
            by_id = {a["id"]: a for a in snap["agents"]}
            self.assertIn(arena.STUDIO_ENGINE_ID, by_id)
            self.assertEqual(by_id[arena.STUDIO_ENGINE_ID]["backend"], "demo")
            self.assertEqual(by_id[arena.STUDIO_ENGINE_ID]["engine_label"], "Demo")
            self.assertEqual(by_id[arena.STUDIO_ENGINE_ID]["model"], "lead-model-x")
            self.assertEqual(by_id[arena.STUDIO_ENGINE_ID]["thinking"], "high")
            self.assertEqual(by_id["medieval-castle"]["model"], "lane-model-1")
            self.assertEqual(by_id["medieval-castle"]["thinking"], "low")
            self.assertEqual(by_id["pirate-cove"]["model"], "lane-model-2")
            self.assertEqual(by_id["pirate-cove"]["thinking"], "xhigh")

            # 3. _resolve_slot_cli_model never leaks synthetic multi-engine display labels into CLI flags
            mgr.is_multi_engine = True
            mgr.model = "Agy vs Codex"
            mgr.explicit_model = ""
            slot_no_mod = arena.AgentSlot({"id": "w1", "index": "01", "title": "W1", "backend": "codex"})
            slot_with_mod = arena.AgentSlot({"id": "w2", "index": "02", "title": "W2", "backend": "agy", "model": "custom-agy"})
            self.assertEqual(mgr._resolve_slot_cli_model(slot_no_mod), "")
            self.assertEqual(mgr._resolve_slot_cli_model(slot_with_mod), "custom-agy")
        finally:
            mgr.close()

        # 4. Arena UI exposes per-pane engine/model/effort selectors and multi backend option
        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        for token in (
            'value="multi"',
            "pane-config-bar",
            "pane-engine-select",
            "pane-model-select",
            "pane-effort-select",
            "pane-model-refresh",
            "pane-engine-pill",
            "pane-model-tag",
        ):
            self.assertIn(token, html_txt)

    def test_saved_local_custom_prompts_storage_api_and_reuse(self):
        import io
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Copy worlds.json so built-in ID collision protection is exercised
            (root / "worlds.json").write_text(
                (catalog.ROOT / "worlds.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )

            # 1. Initially empty — saving is optional
            self.assertEqual(catalog.load_saved_custom_prompts(root), [])

            # 2. Save custom art & animation prompts locally
            p1 = catalog.save_custom_prompt(
                "Create a cozy voxel ramen shop under a rainy neon viaduct.",
                title="Rainy Ramen Shop",
                kind="art",
                root=root,
            )
            self.assertEqual(p1["id"], "rainy-ramen-shop")
            self.assertEqual(p1["kind"], "art")
            self.assertTrue(p1["custom"])
            self.assertTrue(p1["saved"])

            # Updating exact same (kind, prompt) updates title in-place without duplicating
            p1_upd = catalog.save_custom_prompt(
                "Create a cozy voxel ramen shop under a rainy neon viaduct.",
                title="Midnight Ramen Shop",
                kind="art",
                root=root,
            )
            self.assertEqual(p1_upd["id"], "rainy-ramen-shop")
            self.assertEqual(p1_upd["title"], "Midnight Ramen Shop")
            self.assertEqual(len(catalog.load_saved_custom_prompts(root)), 1)

            # Colliding title with built-in catalog ID never shadows built-in worlds/animations
            p2 = catalog.save_custom_prompt(
                "Create a voxel animation of a goalkeeper scoring from their own box.",
                title="Soccer Super Goal",
                kind="animation",
                root=root,
            )
            self.assertEqual(p2["id"], "soccer-super-goal-custom")
            self.assertEqual(p2["kind"], "animation")

            # Saved prompts appear in load_catalog & all_catalog_worlds and can be selected by ID
            cat = catalog.load_catalog(root)
            self.assertEqual(len(cat["worlds"]), 24)
            self.assertEqual(len(cat["custom_prompts"]), 2)
            combined = catalog.all_catalog_worlds(cat)
            picked = catalog.select_worlds(combined, select=["medieval-castle", "rainy-ramen-shop"], allow_duplicates=True)
            self.assertEqual([w["id"] for w in picked], ["medieval-castle", "rainy-ramen-shop"])
            self.assertFalse(bool(picked[0].get("custom")))
            self.assertTrue(bool(picked[1].get("custom")))
            self.assertIn("ramen shop", picked[1]["prompt"])

            # 3. ArenaHub HTTP APIs (/api/config, /api/custom-prompts, /save, /delete) & post-test saving
            hub = arena.ArenaHub(root=root)
            try:
                handler_cls = arena.make_handler(hub)

                def _req(method, path, payload=None):
                    raw = json.dumps(payload).encode("utf-8") if payload is not None else b""
                    h = handler_cls.__new__(handler_cls)
                    h.path = path
                    h.headers = {"Content-Length": str(len(raw))}
                    h.rfile = io.BytesIO(raw)
                    h.wfile = io.BytesIO()
                    h.server = mock.Mock(read_only_xr=False, xr_info=None)
                    status_box = {}
                    h.send_response = lambda code, msg=None: status_box.setdefault("code", int(code))
                    h.send_header = lambda k, v: None
                    h.end_headers = lambda: None
                    h.send_error = lambda code, msg=None: status_box.setdefault("code", int(code))
                    if method == "GET":
                        h.do_GET()
                    else:
                        h.do_POST()
                    body_bytes = h.wfile.getvalue()
                    return status_box.get("code"), (json.loads(body_bytes.decode("utf-8")) if body_bytes else {})

                # /api/config includes custom_prompts
                code, cfg_res = _req("GET", "/api/config")
                self.assertEqual(code, 200)
                self.assertEqual(len(cfg_res["custom_prompts"]), 2)

                # Running a custom prompt test does NOT auto-save it (optional!)
                test_prompt = "Create a voxel animation of a paper plane gliding across a sunlit classroom."
                snap = hub.start_run(
                    {
                        "count": 1,
                        "parallel": 1,
                        "backend": "demo",
                        "mode": "scratch",
                        "track": "custom",
                        "custom_prompt": test_prompt,
                        "custom_title": "Paper Plane Classroom",
                        "custom_kind": "animation",
                        "model": "Demo",
                    }
                )
                self.assertEqual(snap["custom_prompt"], test_prompt)
                self.assertEqual(snap["agents"][0]["prompt"], test_prompt)
                self.assertEqual(len(catalog.load_saved_custom_prompts(root)), 2)
                hub.stop_all()

                # Save after the test via POST /api/custom-prompts/save
                code, save_res = _req(
                    "POST",
                    "/api/custom-prompts/save",
                    {"prompt": test_prompt, "title": "Paper Plane Classroom", "kind": "animation"},
                )
                self.assertEqual(code, 200)
                self.assertTrue(save_res["ok"])
                self.assertEqual(save_res["prompt"]["id"], "paper-plane-classroom")
                self.assertEqual(len(save_res["prompts"]), 3)

                # GET /api/custom-prompts returns all 3
                code, list_res = _req("GET", "/api/custom-prompts")
                self.assertEqual(code, 200)
                self.assertEqual(len(list_res["prompts"]), 3)

                # Reuse saved custom prompt directly by ID in a new run
                snap_reuse = hub.start_run(
                    {
                        "count": 1,
                        "parallel": 1,
                        "backend": "demo",
                        "mode": "scratch",
                        "worlds": ["paper-plane-classroom"],
                        "model": "Demo",
                    }
                )
                self.assertEqual(snap_reuse["agents"][0]["id"], "paper-plane-classroom")
                self.assertEqual(snap_reuse["agents"][0]["prompt"], test_prompt)
                hub.stop_all()

                # Archived custom run restores custom_prompt/custom_kind for post-test saving
                arch_dir = root / "runs" / "archived-custom-test"
                (arch_dir / "tools").mkdir(parents=True)
                (arch_dir / "tools" / "run.json").write_text(
                    json.dumps(
                        {
                            "run": "archived-custom-test",
                            "model": "Test",
                            "mode": "scratch",
                            "track": "custom",
                            "kind": "animation",
                            "custom_prompt": "Create a voxel comet orbiting a miniature lighthouse.",
                            "custom_title": "Comet Lighthouse",
                            "worlds": ["comet-lighthouse"],
                        }
                    ),
                    encoding="utf-8",
                )
                (arch_dir / "comet-lighthouse").mkdir(parents=True)
                (arch_dir / "comet-lighthouse" / "index.html").write_text("<html></html>", encoding="utf-8")
                loaded = hub.load_local_run("runs/archived-custom-test")
                self.assertEqual(loaded["custom_prompt"], "Create a voxel comet orbiting a miniature lighthouse.")
                self.assertEqual(loaded["custom_title"], "Comet Lighthouse")
                self.assertEqual(loaded["custom_kind"], "animation")
                self.assertEqual(loaded["agents"][0]["prompt"], "Create a voxel comet orbiting a miniature lighthouse.")

                # Delete via POST /api/custom-prompts/delete
                code, del_res = _req("POST", "/api/custom-prompts/delete", {"id": "paper-plane-classroom"})
                self.assertEqual(code, 200)
                self.assertTrue(del_res["ok"])
                self.assertEqual(len(del_res["prompts"]), 2)

                # Deleting missing ID returns 404
                code, _ = _req("POST", "/api/custom-prompts/delete", {"id": "paper-plane-classroom"})
                self.assertEqual(code, 404)
            finally:
                hub.close_all()

        # 4. UI & .gitignore wiring
        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        for token in (
            "saveCustomPromptBtn",
            "saveRunPromptBtn",
            "modalSavePromptBtn",
            "savedCustomPromptsRow",
            "/api/custom-prompts/save",
            "/api/custom-prompts/delete",
            "★ Saved Custom Prompts",
        ):
            self.assertIn(token, html_txt)
        gitignore_txt = (catalog.ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("custom-prompts.json", gitignore_txt)

    def test_first_person_walk_preview_injection_and_endpoints(self):
        import io
        from unittest import mock

        # 1. Static runtime & engine hooks exist
        self.assertTrue(arena.WALK_JS.is_file())
        walk_js = arena.WALK_JS.read_text(encoding="utf-8")
        for token in (
            "SpatialBoxes",
            "createVoxelForgeAdapter",
            "createVoxelAnimAdapter",
            "createThreeAdapter",
            "voxel-walk-toggle",
            "voxel-walk-state",
            "window.__VOXEL_WALK__",
        ):
            self.assertIn(token, walk_js)

        self.assertIn("staticBytes,", (catalog.ROOT / "src" / "engine.js").read_text(encoding="utf-8"))
        self.assertIn("setFirstPerson(", (catalog.ROOT / "src-anim" / "engine.js").read_text(encoding="utf-8"))

        # 2. inject_walk_html augments archived Voxel Forge HTML in memory without modifying disk
        ex_castle = catalog.ROOT / "examples" / "deepseek-v4.1-flash-24w" / "medieval-castle" / "index.html"
        if ex_castle.is_file():
            raw = ex_castle.read_bytes()
            patched = arena.inject_walk_html(raw).decode("utf-8")
            self.assertIn("/walk/voxel-walk.js", patched)
            self.assertIn("api._xr =", patched)
            self.assertIn("staticBytes", patched)
            self.assertIn("waterLevel", patched)

        # 3. HTTP endpoints serve /walk/voxel-walk.js and respect ?capture=1 vs ?xr=1 vs default walk preview
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            world_dir = root / "medieval-castle"
            world_dir.mkdir(parents=True)
            (world_dir / "index.html").write_text(
                "<!doctype html><html><body><canvas id='stage'></canvas></body></html>",
                encoding="utf-8",
            )
            hub = arena.ArenaHub(root=root)
            try:
                handler_cls = arena.make_handler(hub)
                ro_cls = arena.make_handler(hub, read_only_xr=True)

                def _get(cls, path):
                    h = cls.__new__(cls)
                    h.path = path
                    h.headers = {}
                    h.rfile = io.BytesIO(b"")
                    h.wfile = io.BytesIO()
                    h.server = mock.Mock(read_only_xr=(cls is ro_cls), xr_info=None)
                    status_box = {}
                    h.send_response = lambda code, msg=None: status_box.setdefault("code", int(code))
                    h.send_header = lambda k, v: None
                    h.end_headers = lambda: None
                    h.send_error = lambda code, msg=None: status_box.setdefault("code", int(code))
                    h.do_GET()
                    return status_box.get("code"), h.wfile.getvalue().decode("utf-8", errors="replace")

                # /walk/voxel-walk.js accessible on both main & read-only sidecar servers
                code, js_body = _get(handler_cls, "/walk/voxel-walk.js")
                self.assertEqual(code, 200)
                self.assertIn("__VOXEL_WALK__", js_body)
                code_ro, js_ro = _get(ro_cls, "/walk/voxel-walk.js")
                self.assertEqual(code_ro, 200)
                self.assertIn("__VOXEL_WALK__", js_ro)

                # Default preview injects walk runtime
                code, html_walk = _get(handler_cls, "/preview/medieval-castle/index.html")
                self.assertEqual(code, 200)
                self.assertIn("/walk/voxel-walk.js", html_walk)
                self.assertNotIn("/xr/voxel-xr.js", html_walk)

                # ?capture=1 keeps preview completely clean (no walk/XR injection)
                code, html_cap = _get(handler_cls, "/preview/medieval-castle/index.html?capture=1")
                self.assertEqual(code, 200)
                self.assertNotIn("/walk/voxel-walk.js", html_cap)
                self.assertNotIn("/xr/voxel-xr.js", html_cap)

                # ?xr=1 injects WebXR runtime instead of walk runtime
                code, html_xr = _get(handler_cls, "/preview/medieval-castle/index.html?xr=1")
                self.assertEqual(code, 200)
                self.assertIn("/xr/voxel-xr.js", html_xr)
                self.assertNotIn("/walk/voxel-walk.js", html_xr)
            finally:
                hub.close_all()

        # 4. Mission Control modal wires Walk Inside button & postMessage bridge
        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        for token in (
            "modalWalkBtn",
            "toggleModalWalk",
            "voxel-walk-toggle",
            "voxel-walk-state",
            "voxel-walk-exit",
        ):
            self.assertIn(token, html_txt)

    def test_bitmap_track_engine_prepare_build_and_walk(self):
        import build

        # 1. src-bitmap engine & guide exist
        for rel in ("src-bitmap/engine.js", "src-bitmap/controls.js", "src-bitmap/frame.html", "docs/BITMAP_SCENE_GUIDE.md"):
            self.assertTrue((catalog.ROOT / rel).is_file(), f"missing {rel}")
        self.assertIn("bitmap", catalog.VALID_TRACKS)
        self.assertIn("bitmap", catalog.VALID_KINDS)

        # 2. prepare_run with track="bitmap" + mode="fixed-engine" copies src-bitmap/ and writes HD-2D bitmap prompt.md
        with tempfile.TemporaryDirectory() as tmp:
            dest = prepare_run.prepare(
                "bitmap-castle-2",
                "Test Model",
                worlds_count=2,
                select=["medieval-castle", "cyberpunk-alley"],
                parallel=2,
                mode="fixed-engine",
                track="bitmap",
                dest_root=tmp,
            )
            cfg = catalog.load_run_config(dest)
            self.assertEqual(cfg["track"], "bitmap")
            self.assertEqual(cfg["kind"], "bitmap")
            self.assertEqual(
                (dest / "src" / "engine.js").read_bytes(),
                (catalog.ROOT / "src-bitmap" / "engine.js").read_bytes(),
            )
            self.assertEqual(
                (dest / "docs" / "SCENE_GUIDE.md").read_bytes(),
                (catalog.ROOT / "docs" / "BITMAP_SCENE_GUIDE.md").read_bytes(),
            )
            prompt_txt = (dest / "medieval-castle" / "prompt.md").read_text(encoding="utf-8")
            self.assertIn("HD-2D Bitmap", prompt_txt)
            self.assertTrue(catalog.is_bitmap_world(run_cfg=cfg))

            # 3. build.py assembles standalone HTML using src-bitmap/ engine
            (dest / "src" / "medieval-castle.js").write_text(
                'B.setWorld({ title: "Castle", build(B){ B.block(0,2,0,4,4,4,"#aa8866"); } });\n',
                encoding="utf-8",
            )
            orig_root = build.root
            try:
                build.root = dest
                built = build.build(only={"medieval-castle"}, quiet=True)
            finally:
                build.root = orig_root
            self.assertEqual(built, ["medieval-castle"])
            out_html = (dest / "medieval-castle" / "index.html").read_text(encoding="utf-8")
            self.assertIn("pixel-forge-hd2d", out_html)
            self.assertIn("B.setWorld", out_html)

            # 4. Walk runtime supports pixel-forge-hd2d & Arena demo run supports track="bitmap"
            patched = arena.inject_walk_html(out_html.encode("utf-8")).decode("utf-8")
            self.assertIn("/walk/voxel-walk.js", patched)
            self.assertIn("createBitmapAdapter", arena.WALK_JS.read_text(encoding="utf-8"))

            mgr = arena.ArenaManager(root=catalog.ROOT)
            try:
                snap = mgr.start_run({
                    "count": 2,
                    "parallel": 2,
                    "backend": "demo",
                    "mode": "fixed-engine",
                    "track": "bitmap",
                    "model": "Demo Bitmap",
                })
                self.assertEqual(snap["track"], "bitmap")
                self.assertTrue(all(a["kind"] == "bitmap" for a in snap["agents"]))
            finally:
                mgr.close()

        # 5. Mission Control UI exposes HD-2D Bitmap track & custom kind, and never clones Export As across sessions
        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertIn('value="bitmap">HD-2D Bitmap (24)</option>', html_txt)
        self.assertIn('value="bitmap">HD-2D Bitmap</option>', html_txt)
        self.assertIn('exportModel: "",', html_txt)
        self.assertIn("function clearStaleExportAlias()", html_txt)

    def test_bitmap_film_motion_and_titles(self):
        import film
        import sheet
        import stats as stats_mod

        # 1. src-bitmap engine exposes present() and deterministic setParticlesAt()
        eng_src = (catalog.ROOT / "src-bitmap" / "engine.js").read_text(encoding="utf-8")
        self.assertIn("present(t = rig.time", eng_src)
        self.assertIn("setParticlesAt(rig.time)", eng_src)

        # 2. film.py + film_overlay.js support both present() and renderAt() and switch labels for bitmap
        overlay_src = (catalog.ROOT / "tools" / "film_overlay.js").read_text(encoding="utf-8")
        self.assertIn("worldPresentFn", overlay_src)
        self.assertIn("window.world.renderAt", overlay_src)
        self.assertIn("One Bitmap Benchmark.", overlay_src)
        self.assertIn("BITMAP PIXELS", overlay_src)
        self.assertIn("AUTONOMOUS HD-2D BITMAP STUDY", overlay_src)

        with tempfile.TemporaryDirectory() as tmp:
            dest = prepare_run.prepare(
                "bitmap-film-2",
                "Bitmap Model",
                worlds_count=2,
                select=["medieval-castle", "cyberpunk-alley"],
                parallel=2,
                mode="fixed-engine",
                track="bitmap",
                dest_root=tmp,
            )
            start_md = (dest / "START.md").read_text(encoding="utf-8")
            self.assertIn("HD-2D Bitmap Benchmark Run", start_md)

            # Write minimal built HTML + verified JSON + hero PNGs to exercise stats.py, film.py, sheet.py
            from PIL import Image

            heroes_dir = dest / ".captures" / "heroes"
            ver_dir = dest / ".captures" / "run" / "verified"
            heroes_dir.mkdir(parents=True, exist_ok=True)
            ver_dir.mkdir(parents=True, exist_ok=True)
            for wid in ("medieval-castle", "cyberpunk-alley"):
                (dest / "src" / f"{wid}.js").write_text(
                    'B.setWorld({ title: "Demo", build(B){ B.block(0,2,0,4,4,4,"#aa8866"); } });\n',
                    encoding="utf-8",
                )
                (dest / wid / "index.html").write_text("<html></html>", encoding="utf-8")
                (ver_dir / f"{wid}.json").write_text(
                    json.dumps({"count": 24576, "console_errors": 0, "page_errors": 0, "browser_errors": 0}),
                    encoding="utf-8",
                )
                Image.new("RGB", (320, 180), (40, 70, 110)).save(heroes_dir / f"{wid}.png")

            st = stats_mod.compile_stats(dest)
            self.assertEqual(st.get("track"), "bitmap")
            self.assertEqual(st.get("kind"), "bitmap")
            self.assertIn("HD-2D Bitmap Benchmark", st.get("benchmark", ""))
            self.assertIn("HD-2D pixel-art bitmaps", st.get("renderer", ""))
            self.assertIn("pixel-art bitmap texels", st["methodology"]["voxels"])

            opts = film.scene_opts(st["scenes"][0], st, mode="scene", root=dest)
            self.assertTrue(opts["isBitmap"])
            self.assertEqual(opts["kind"], "bitmap")
            self.assertIn("Bitmap", opts["benchmarkTitle"])

            out_sheet = sheet.render_sheet(
                stats_path=dest / "benchmark-stats.json",
                heroes_dir=heroes_dir,
                out_path=dest / "contact-sheet.png",
                width=1920,
            )
            self.assertTrue(out_sheet.is_file())
            self.assertGreater(out_sheet.stat().st_size, 5000)

            # 3. _upgrade_run_tools refreshes older copied film_overlay.js / engine.js in existing run dirs
            (dest / "tools" / "film_overlay.js").write_text("// old overlay\n", encoding="utf-8")
            (dest / "src" / "engine.js").write_text("engine: 'pixel-forge-hd2d', renderAt(){}", encoding="utf-8")
            mgr = arena.ArenaManager(root=catalog.ROOT)
            try:
                mgr._upgrade_run_tools(dest)
            finally:
                mgr.close()
            self.assertIn("worldPresentFn", (dest / "tools" / "film_overlay.js").read_text(encoding="utf-8"))
            self.assertIn("present(", (dest / "src" / "engine.js").read_text(encoding="utf-8"))

    def test_identical_explicit_seeds_preserved_across_panes(self):
        cat = catalog.load_catalog(catalog.ROOT)
        # Explicit identical seeds (e.g. comparing reasoning levels with the same seed) must be preserved
        same_seed_specs = [
            {"id": "medieval-castle", "seed": 42, "thinking": "low"},
            {"id": "medieval-castle", "seed": 42, "thinking": "medium"},
            {"id": "medieval-castle", "seed": 42, "thinking": "high"},
        ]
        chosen = catalog.select_worlds(cat["worlds"], select=same_seed_specs, allow_duplicates=True)
        self.assertEqual([w["seed"] for w in chosen], [42, 42, 42])
        self.assertEqual([w["id"] for w in chosen], ["medieval-castle-1", "medieval-castle-2", "medieval-castle-3"])

        # Auto-generated seeds (no explicit seed) remain distinct by default
        auto_chosen = catalog.select_worlds(
            cat["worlds"],
            select=["medieval-castle", "medieval-castle", "medieval-castle"],
            allow_duplicates=True,
        )
        self.assertEqual(len({w["seed"] for w in auto_chosen}), 3)

        # Arena UI allows typing identical seeds across panes without rerolling on blur
        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertNotIn("otherSeeds.has(parsed)", html_txt)
        self.assertNotIn("seenSeeds.has(s.seed)", html_txt)

    def test_hd2d_upgrades_and_simcity_iso_nyc_track(self):
        import build
        import film
        import sheet
        import stats as stats_mod

        # 1. HD-2D upgrades present in src-bitmap/engine.js & guide
        hd_eng = (catalog.ROOT / "src-bitmap" / "engine.js").read_text(encoding="utf-8")
        for token in ("cylinder(", "cone(", "windowGrid(", "archWindow(", "uDof", "dofA", "precision highp int;"):
            self.assertIn(token, hd_eng)

        # 2. SimCity 2000 Iso engine, guide & 12-city catalog exist
        for rel in ("src-iso/engine.js", "src-iso/controls.js", "src-iso/frame.html", "docs/ISO_SCENE_GUIDE.md"):
            self.assertTrue((catalog.ROOT / rel).is_file(), f"missing {rel}")
        iso_eng = (catalog.ROOT / "src-iso" / "engine.js").read_text(encoding="utf-8")
        for token in ("dome(", "park(", "district(", "tileOrders"):
            self.assertIn(token, iso_eng)
        self.assertIn("iso", catalog.VALID_TRACKS)
        self.assertIn("iso", catalog.VALID_KINDS)
        cat = catalog.load_catalog(catalog.ROOT)
        iso_ids = [w["id"] for w in (cat.get("iso_worlds") or [])]
        self.assertGreaterEqual(len(iso_ids), 12)
        for city_id in ("new-york-city", "tokyo", "san-francisco", "paris", "london", "venice", "rome"):
            self.assertIn(city_id, iso_ids)

        # 3. prepare_run + build + stats + film + sheet work end-to-end for track="iso"
        with tempfile.TemporaryDirectory() as tmp:
            dest = prepare_run.prepare(
                "nyc-iso-1",
                "Iso Model",
                worlds_count=1,
                parallel=1,
                mode="fixed-engine",
                track="iso",
                dest_root=tmp,
            )
            cfg = catalog.load_run_config(dest)
            self.assertEqual(cfg["track"], "iso")
            self.assertEqual(cfg["kind"], "iso")
            self.assertEqual(cfg["worlds"], ["new-york-city"])
            self.assertTrue(catalog.is_iso_world(run_cfg=cfg))
            self.assertIn("SimCity 2000", (dest / "new-york-city" / "prompt.md").read_text(encoding="utf-8"))
            self.assertEqual(
                (dest / "src" / "engine.js").read_bytes(),
                (catalog.ROOT / "src-iso" / "engine.js").read_bytes(),
            )
            self.assertEqual(
                (dest / "docs" / "SCENE_GUIDE.md").read_bytes(),
                (catalog.ROOT / "docs" / "ISO_SCENE_GUIDE.md").read_bytes(),
            )

            (dest / "src" / "new-york-city.js").write_text(
                'I.setWorld({ title: "NYC", build(I){ I.terrain(16,16,()=>({h:1,type:"concrete"})); I.box(6,6,2,2,24,"#b8b0a2"); } });\n',
                encoding="utf-8",
            )
            orig_root = build.root
            try:
                build.root = dest
                built = build.build(only={"new-york-city"}, quiet=True)
            finally:
                build.root = orig_root
            self.assertEqual(built, ["new-york-city"])
            out_html = (dest / "new-york-city" / "index.html").read_text(encoding="utf-8")
            self.assertIn("isoforge-2000", out_html)

            from PIL import Image
            heroes_dir = dest / ".captures" / "heroes"
            ver_dir = dest / ".captures" / "run" / "verified"
            heroes_dir.mkdir(parents=True, exist_ok=True)
            ver_dir.mkdir(parents=True, exist_ok=True)
            (ver_dir / "new-york-city.json").write_text(
                json.dumps({"count": 48000, "console_errors": 0, "page_errors": 0, "browser_errors": 0}),
                encoding="utf-8",
            )
            Image.new("RGB", (320, 180), (45, 95, 145)).save(heroes_dir / "new-york-city.png")

            st = stats_mod.compile_stats(dest)
            self.assertEqual(st.get("track"), "iso")
            self.assertEqual(st.get("kind"), "iso")
            self.assertIn("SimCity 2000 Isometric Benchmark", st.get("benchmark", ""))
            opts = film.scene_opts(st["scenes"][0], st, mode="scene", root=dest)
            self.assertTrue(opts["isIso"])
            self.assertFalse(opts["isBitmap"])
            self.assertEqual(opts["kind"], "iso")
            self.assertNotIn("bitmap", opts["benchmarkTitle"].lower())
            overlay_js = (catalog.ROOT / "tools" / "film_overlay.js").read_text(encoding="utf-8")
            self.assertIn("One SimCity 2000 Benchmark.", overlay_js)
            self.assertIn("AUTONOMOUS SIMCITY 2000 ISOMETRIC STUDY", overlay_js)
            sheet_out = sheet.render_sheet(
                stats_path=dest / "benchmark-stats.json",
                heroes_dir=heroes_dir,
                out_path=dest / "contact-sheet.png",
                width=1920,
            )
            self.assertTrue(sheet_out.is_file())

            # Arena demo run supports track="iso" with explicit city + map size selection
            mgr = arena.ArenaManager(root=catalog.ROOT)
            try:
                snap = mgr.start_run({
                    "count": 2,
                    "parallel": 2,
                    "backend": "demo",
                    "mode": "fixed-engine",
                    "track": "iso",
                    "iso_city": "tokyo",
                    "iso_size": 96,
                    "model": "Demo Iso",
                })
                self.assertEqual(snap["track"], "iso")
                self.assertEqual(snap["iso_size"], 96)
                self.assertEqual([a["base_id"] for a in snap["agents"]], ["tokyo", "tokyo"])
                self.assertTrue(all(a["kind"] == "iso" for a in snap["agents"]))
            finally:
                mgr.close()

        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertIn('value="iso">SimCity 2000 Iso (24 Cities)</option>', html_txt)
        self.assertIn('id="isoCitySelect"', html_txt)
        self.assertIn('id="isoSizeSelect"', html_txt)
        self.assertIn('value="iso">SimCity 2000 Iso</option>', html_txt)

    def test_agy_stream_json_event_parsing(self):
        # Verify real `agy --output-format stream-json` init, step_update (delta, tool, usage) & result events
        ev_init = arena.parse_stream_event(
            json.dumps({"event": "init", "init": {"model": "gemini-4-neon-high"}}),
            json_only=True,
        )
        self.assertEqual(ev_init["kind"], "log")
        self.assertIn("gemini-4-neon-high", ev_init["text"])

        ev_usr = arena.parse_stream_event(
            json.dumps({"event": "step_update", "step_update": {"step_index": 0, "state": "DONE", "step_type": "user_input"}}),
            json_only=True,
        )
        self.assertEqual(ev_usr["kind"], "turn_start")

        ev_delta = arena.parse_stream_event(
            json.dumps({"event": "step_update", "step_update": {"step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "Building NYC"}}),
            json_only=True,
        )
        self.assertEqual(ev_delta["kind"], "delta")
        self.assertEqual(ev_delta["text"], "Building NYC")

        ev_tool = arena.parse_stream_event(
            json.dumps({"event": "step_update", "step_update": {"step_index": 2, "state": "ACTIVE", "step_type": "tool", "tool_name": "write_to_file", "tool_info": {"name": "write_to_file", "parameters": {"Path": "src/new-york-city-agy.js"}}}}),
            json_only=True,
        )
        self.assertEqual(ev_tool["kind"], "log")
        self.assertIn("[tool] write_to_file src/new-york-city-agy.js", ev_tool["text"])

        ev_usage = arena.parse_stream_event(
            json.dumps({"event": "step_update", "step_update": {"step_index": 1, "state": "DONE", "step_type": "agent_response", "usage": {"input_tokens": 19643, "output_tokens": 270, "thinking_tokens": 229, "cache_read_tokens": 12000}}}),
            json_only=True,
        )
        self.assertEqual(ev_usage["kind"], "usage")
        self.assertEqual(ev_usage["usage"], {"output": 270, "input": 19643, "cache": 12000})

        ev_res = arena.parse_stream_event(
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "usage": {"input_tokens": 19643, "output_tokens": 270, "cache_read_tokens": 12000}}}),
            json_only=True,
        )
        self.assertEqual(ev_res["kind"], "usage")
        self.assertEqual(ev_res["scope"], "cumulative")
        self.assertEqual(ev_res["usage"]["output"], 270)

    def test_effective_run_model_from_per_pane_specs_and_top_run_id_pill(self):
        # 1. All panes override top-bar default model -> resolve_effective_run_model returns actual pane model
        cfg_same = {
            "model": "mtplx-qwen4-35b-a3b-optimized-quality",
            "world_specs": [
                {"id": "soccer-super-goal-1", "model": "deepseek-v4.1-flash", "thinking": "off"},
                {"id": "soccer-super-goal-2", "model": "deepseek-v4.1-flash", "thinking": "low"},
                {"id": "soccer-super-goal-3", "model": "deepseek-v4.1-flash", "thinking": "high"},
                {"id": "soccer-super-goal-4", "model": "deepseek-v4.1-flash", "thinking": "max"},
            ],
        }
        self.assertEqual(catalog.resolve_effective_run_model(cfg_same), "deepseek-v4.1-flash")
        self.assertEqual(catalog.resolve_export_model(cfg_same), "deepseek-v4.1-flash")

        # 2. Multi-model panes -> resolves to "modelA vs modelB"
        cfg_multi = {
            "model": "Agy vs Codex vs Pi",
            "world_specs": [
                {"id": "nyc-1", "model": "gpt-6.3-astra"},
                {"id": "nyc-2", "model": "gemini-4-neon-high"},
                {"id": "nyc-3", "model": "deepseek-v4.1-flash"},
            ],
        }
        self.assertEqual(
            catalog.resolve_effective_run_model(cfg_multi),
            "gpt-6.3-astra vs gemini-4-neon-high vs deepseek-v4.1-flash",
        )

        # 3. Explicit export_model still wins over per-pane models
        cfg_alias = dict(cfg_same, export_model="Stealth-X")
        self.assertEqual(catalog.resolve_export_model(cfg_alias), "Stealth-X")

        # 4. Mission Control top session bar includes always-visible click-to-copy Run ID pill
        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertIn('id="topRunIdPill"', html_txt)
        self.assertIn('id="topRunIdVal"', html_txt)

    def test_single_pane_rebuild_cleans_only_target_pane(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "worlds.json").write_text((catalog.ROOT / "worlds.json").read_text(encoding="utf-8"))

            def seed_run(rdir: Path):
                (rdir / "tools").mkdir(parents=True, exist_ok=True)
                (rdir / "src").mkdir(parents=True, exist_ok=True)
                (rdir / ".captures" / "run" / "verified").mkdir(parents=True, exist_ok=True)
                (rdir / ".captures" / "heroes").mkdir(parents=True, exist_ok=True)
                (rdir / "tools" / "run.json").write_text(json.dumps({
                    "run": rdir.name,
                    "mode": "fixed-engine",
                    "track": "iso",
                    "iso_size": 96,
                    "prompt_style": "creative",
                    "model": "TestModel",
                    "worlds": ["world-a", "world-b"],
                    "world_specs": [
                        {"id": "world-a", "title": "World A", "model": "ModelA", "backend": "pi"},
                        {"id": "world-b", "title": "World B", "model": "ModelB", "backend": "pi"},
                    ],
                }), encoding="utf-8")
                for wid in ("world-a", "world-b"):
                    (rdir / wid).mkdir(parents=True, exist_ok=True)
                    (rdir / wid / "prompt.md").write_text(f"# Prompt for {wid}\n", encoding="utf-8")
                    (rdir / wid / "index.html").write_text("<html></html>", encoding="utf-8")
                    (rdir / wid / "showcase.mp4").write_bytes(b"mp4bytes")
                    (rdir / "src" / f"{wid}.js").write_text("// scene", encoding="utf-8")
                    cap = rdir / ".captures" / "agents" / wid
                    cap.mkdir(parents=True, exist_ok=True)
                    (cap / "timing.json").write_text("{}", encoding="utf-8")
                    (cap / "preview-passes.json").write_text('{"passes": 2}', encoding="utf-8")
                    (rdir / ".captures" / "run" / "verified" / f"{wid}.json").write_text(
                        json.dumps({"rendered_voxels": 9999, "browser_errors": 0}),
                        encoding="utf-8",
                    )
                    (rdir / ".captures" / "heroes" / f"{wid}.png").write_bytes(b"png")

            run_dir = root / "runs" / "rebuild-test-2w"
            seed_run(run_dir)
            ex_dir = root / "examples" / "readonly-ex-2w"
            seed_run(ex_dir)

            mgr = arena.ArenaManager(root=root)
            try:
                loaded = mgr.load_local_run("runs/rebuild-test-2w")
                self.assertFalse(loaded["read_only"])
                self.assertEqual(loaded["iso_size"], 96)
                slot_a = mgr.slots_by_id["world-a"]
                slot_b = mgr.slots_by_id["world-b"]
                slot_a.output_tokens = 1111
                slot_a.passes = 2
                slot_b.output_tokens = 2222
                slot_b.passes = 2

                # Reject rebuild without a specific world_id
                with self.assertRaises(ValueError):
                    mgr.retry_agent(world_id=None, fresh_session=True, rebuild=True)

                # Rebuild ONLY world-a (mock worker spawn to inspect queued state deterministically)
                with mock.patch.object(mgr, "_ensure_workers_locked") as mock_spawn:
                    snap = mgr.retry_agent(world_id="world-a", fresh_session=True, rebuild=True)
                    mock_spawn.assert_called_once()

                self.assertTrue(snap["running"])
                self.assertFalse(snap["archived"])
                # Target pane artifacts removed, prompt.md preserved
                self.assertTrue((run_dir / "world-a" / "prompt.md").is_file())
                self.assertFalse((run_dir / "src" / "world-a.js").exists())
                self.assertFalse((run_dir / "world-a" / "index.html").exists())
                self.assertFalse((run_dir / "world-a" / "showcase.mp4").exists())
                self.assertFalse((run_dir / ".captures" / "agents" / "world-a").exists())
                self.assertFalse((run_dir / ".captures" / "run" / "verified" / "world-a.json").exists())
                self.assertFalse((run_dir / ".captures" / "heroes" / "world-a.png").exists())

                # Target slot reset & queued
                self.assertEqual(slot_a.status, "queued")
                self.assertEqual(slot_a.output_tokens, 0)
                self.assertEqual(slot_a.rendered_voxels, 0)
                self.assertEqual(slot_a.passes, 0)
                self.assertEqual(slot_a.resume_count, 0)
                self.assertEqual(slot_a.session_gen, 1)
                self.assertFalse(slot_a.has_showcase)
                self.assertEqual([s.id for _, s in mgr._work_queue], ["world-a"])

                # Other pane completely untouched on disk and in memory
                self.assertTrue((run_dir / "world-b" / "prompt.md").is_file())
                self.assertTrue((run_dir / "src" / "world-b.js").is_file())
                self.assertTrue((run_dir / "world-b" / "index.html").is_file())
                self.assertTrue((run_dir / "world-b" / "showcase.mp4").is_file())
                self.assertTrue((run_dir / ".captures" / "agents" / "world-b" / "timing.json").is_file())
                self.assertTrue((run_dir / ".captures" / "run" / "verified" / "world-b.json").is_file())
                self.assertTrue((run_dir / ".captures" / "heroes" / "world-b.png").is_file())
                self.assertEqual(slot_b.status, "done")
                self.assertEqual(slot_b.output_tokens, 2222)
                self.assertEqual(slot_b.rendered_voxels, 9999)
                self.assertTrue(slot_b.has_showcase)

                # Read-only examples/ run refuses single-pane rebuild
                mgr.running = False
                loaded_ex = mgr.load_local_run("examples/readonly-ex-2w")
                self.assertTrue(loaded_ex["read_only"])
                with self.assertRaises(ValueError):
                    mgr.retry_agent(world_id="world-a", fresh_session=True, rebuild=True)
                self.assertTrue((ex_dir / "src" / "world-a.js").is_file())
            finally:
                mgr.stop_all()

        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertIn('id="modalRedoBtn"', html_txt)
        self.assertIn("redo-btn", html_txt)
        self.assertIn("async function redoPane(", html_txt)
        self.assertIn("rebuild: true", html_txt)

    def test_gallery_runs_index_sorted_by_date_desc(self):
        import judge

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "worlds.json").write_text((catalog.ROOT / "worlds.json").read_text(encoding="utf-8"))

            def make_run(rel_path, run_id, gen_at, track="art", worlds=None, iso_size=None):
                rdir = root / rel_path
                wlist = worlds or ["medieval-castle"]
                (rdir / "tools").mkdir(parents=True, exist_ok=True)
                rc_obj = {
                    "run": run_id,
                    "track": track,
                    "worlds": wlist,
                }
                if iso_size:
                    rc_obj["iso_size"] = iso_size
                (rdir / "tools" / "run.json").write_text(json.dumps(rc_obj), encoding="utf-8")
                if iso_size:
                    (rdir / "src").mkdir(parents=True, exist_ok=True)
                for wid in wlist:
                    (rdir / wid).mkdir(parents=True, exist_ok=True)
                    (rdir / wid / "index.html").write_text("<html></html>", encoding="utf-8")
                    if iso_size:
                        (rdir / "src" / f"{wid}.js").write_text(
                            f"settings: {{ gridW: {iso_size}, gridD: {iso_size} }}",
                            encoding="utf-8",
                        )
                (rdir / "benchmark-stats.json").write_text(json.dumps({
                    "run": run_id,
                    "model": f"Model-{run_id}",
                    "track": track,
                    "generated_at": gen_at,
                    "totals": {"rendered_voxels": 1000},
                }), encoding="utf-8")

            # Deliberately name older runs alphabetically BEFORE newer runs
            make_run("runs/arena-12w-20261220-100000", "arena-12w-20261220-100000", "2026-12-20T10:00:00Z", track="bitmap", worlds=["medieval-castle", "mediterranean-harbor", "floating-sky-island", "pirate-cove"])
            make_run("runs/arena-4w-20261224-090000", "arena-4w-20261224-090000", "2026-12-24T09:00:00Z", track="iso", worlds=["new-york-city-codex", "new-york-city-pi-1", "tokyo"], iso_size=96)
            make_run("runs/arena-8w-20261222-153000", "arena-8w-20261222-153000", "2026-12-22T15:30:00Z", track="animation", worlds=["soccer-super-goal-1", "soccer-super-goal-2"])
            make_run("examples/aa-old-example", "aa-old-example", "2026-12-18T11:00:00Z", track="art", worlds=["medieval-castle"])

            _, payload = judge.build_runs_index(root=root)
            ids = [r["id"] for r in payload["runs"]]
            self.assertEqual(
                ids,
                [
                    "arena-4w-20261224-090000",
                    "arena-8w-20261222-153000",
                    "arena-12w-20261220-100000",
                    "aa-old-example",
                ],
            )
            self.assertEqual(payload["runs"][0]["generated_at"], "2026-12-24T09:00:00Z")
            self.assertGreater(payload["runs"][0]["mtime"], payload["runs"][1]["mtime"])
            self.assertEqual(payload["runs"][0]["iso_map_size"], "96×96")
            self.assertEqual(payload["runs"][0]["tags"], ["SimCity Iso", "96×96", "New York City", "Tokyo"])
            self.assertEqual(payload["runs"][1]["tags"], ["Animation", "Soccer Super Goal"])
            self.assertEqual(payload["runs"][2]["tags"], ["HD-2D Bitmap", "4 Worlds"])
            self.assertEqual(payload["runs"][3]["tags"], ["Voxel Art", "Medieval Castle"])

            # arena.scan_local_runs (backing Comparison Video Studio & Past Runs) also emits matching tags
            scanned = {r["run_id"]: r for r in arena.scan_local_runs(root=root)}
            self.assertEqual(scanned["arena-4w-20261224-090000"]["iso_map_size"], "96×96")
            self.assertEqual(scanned["arena-4w-20261224-090000"]["tags"], ["SimCity Iso", "96×96", "New York City", "Tokyo"])
            self.assertEqual(scanned["arena-8w-20261222-153000"]["tags"], ["Animation", "Soccer Super Goal"])
            self.assertEqual(scanned["arena-12w-20261220-100000"]["tags"], ["HD-2D Bitmap", "4 Worlds"])

        gal_txt = (catalog.ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("function runSortTimestamp(", gal_txt)
        self.assertIn("runSortTimestamp(b) - runSortTimestamp(a)", gal_txt)
        self.assertIn('id="taskFilterSelect"', gal_txt)
        self.assertIn('id="runTagsRow"', gal_txt)
        self.assertIn("async function applyTaskFilter(", gal_txt)

        arena_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertIn('id="cmpTaskFilter"', arena_txt)
        self.assertIn("function populateCmpTaskFilter(", arena_txt)
        self.assertIn("cmp-task-tag", arena_txt)

    def test_simcity_iso_24_cities_one_per_pane(self):
        cat = catalog.load_catalog(catalog.ROOT)
        isos = cat.get("iso_worlds") or []
        self.assertEqual(len(isos), 24)
        ids = [w["id"] for w in isos]
        self.assertEqual(len(set(ids)), 24)
        self.assertEqual(ids[0], "new-york-city")
        self.assertEqual(ids[-1], "toronto")
        for idx, w in enumerate(isos, 1):
            self.assertEqual(w["index"], f"{idx:02d}")
            self.assertEqual(w["kind"], "iso")
            self.assertTrue(w.get("prompt"))
            self.assertTrue(w.get("prompt_creative"))

        # Preparing a 24-city iso run gives each pane a unique city (1..24)
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = prepare_run.prepare(
                "iso-24",
                "TestModel",
                worlds_count=24,
                parallel=4,
                mode="fixed-engine",
                track="iso",
                dest_root=Path(tmp),
            )
            cfg = json.loads((run_dir / "tools" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["world_count"], 24)
            self.assertEqual(len(set(cfg["worlds"])), 24)
            self.assertEqual(cfg["worlds"], ids)
            self.assertEqual(cfg["track"], "iso")

        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertIn("SimCity 2000 Iso (24 Cities)", html_txt)
        self.assertIn('option value="__all__" selected>All 24 Cities (1 per pane)', html_txt)
        self.assertIn("function syncModelInputForBackend(", html_txt)
        self.assertIn("syncBackendUI({ applyToSlots: true, resetModel: true })", html_txt)

    def test_hybrid_mode_coordinator_plan_workers_review_and_telemetry(self):
        import time
        from unittest import mock
        import stats as stats_mod
        import sheet
        from PIL import Image

        self.assertIn("hybrid", catalog.VALID_MODES)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "worlds.json").write_text((catalog.ROOT / "worlds.json").read_text(encoding="utf-8"))
            run_dir = prepare_run.prepare(
                "hybrid-2w",
                "LocalWorker",
                worlds_count=2,
                parallel=2,
                mode="hybrid",
                coordinator_model="FrontierCoord",
                dest_root=root / "runs",
            )
            self.assertTrue((run_dir / "plan").is_dir())
            self.assertTrue((run_dir / "src" / "engine.js").is_file())
            cfg = json.loads((run_dir / "tools" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["mode"], "hybrid")
            self.assertEqual(cfg["coordinator_model"], "FrontierCoord")
            self.assertEqual(catalog.resolve_effective_run_model(cfg), "FrontierCoord -> LocalWorker")

            # Prompt builders for Phase 0, Phase 1, Phase 2, and Phase 2b
            cat = catalog.load_catalog(catalog.ROOT)
            w2 = cat["worlds"][:2]
            p0 = arena.build_hybrid_coordinator_plan_prompt(w2)
            self.assertIn("plan/manifest.json", p0)
            self.assertIn("plan/<world-id>.md", p0)
            p1 = arena.build_worker_prompt(w2[0], "hybrid", max_passes=3)
            self.assertIn("plan/manifest.json", p1)
            self.assertIn(f"plan/{w2[0]['id']}.md", p1)
            p2 = arena.build_hybrid_coordinator_review_prompt(w2)
            self.assertIn("plan/review.json", p2)
            p2b = arena.build_worker_prompt(w2[0], "hybrid", max_passes=3, review_feedback="Raise the central keep tower by 6 voxels")
            self.assertIn("Phase 2b Coordinator QA Revision", p2b)
            self.assertIn("Raise the central keep tower by 6 voxels", p2b)

            # Simulate full 3-phase Hybrid execution with 1 targeted revision in Phase 2b
            mgr = arena.ArenaManager(root=root)
            calls_seen = []
            try:
                def fake_run_slot(slot, slot_idx, trigger_finish_check=True):
                    now_iso = arena.utc_now()
                    calls_seen.append((slot.id, slot.role, slot.coordinator_stage, slot.revision_round))
                    with slot.lock:
                        slot.status = "coding"
                        slot.started_at = slot.started_at or now_iso
                        slot.started_mono = slot.started_mono or time.monotonic() - 1.0
                    if slot.role == "coordinator":
                        plan_dir = Path(mgr.run_dir) / "plan"
                        plan_dir.mkdir(parents=True, exist_ok=True)
                        if slot.coordinator_stage == "plan":
                            (plan_dir / "manifest.json").write_text(json.dumps({"art_direction": "bold silhouettes"}), encoding="utf-8")
                            for s in mgr.slots:
                                if s.role != "coordinator":
                                    (plan_dir / f"{s.id}.md").write_text(f"# Plan for {s.id}\n", encoding="utf-8")
                            with slot.lock:
                                slot.output_tokens += 400
                                slot.committed_output_tokens = slot.output_tokens
                                slot.calls += 1
                        else:
                            # Mark first world revise, second world approve
                            wids = [s.id for s in mgr.slots if s.role != "coordinator"]
                            (plan_dir / "review.json").write_text(json.dumps({
                                "summary": "Good work, polish castle tower",
                                "worlds": {
                                    wids[0]: {"score": 6, "status": "revise", "feedback": "Add banners and warmer torch glow"},
                                    wids[1]: {"score": 9, "status": "approve", "feedback": "Great harbor composition"},
                                },
                            }), encoding="utf-8")
                            with slot.lock:
                                slot.output_tokens += 200
                                slot.committed_output_tokens = slot.output_tokens
                                slot.calls += 1
                    else:
                        (Path(mgr.run_dir) / "src" / f"{slot.id}.js").write_text("// hybrid scene", encoding="utf-8")
                        (Path(mgr.run_dir) / slot.id).mkdir(parents=True, exist_ok=True)
                        (Path(mgr.run_dir) / slot.id / "index.html").write_text("<html></html>", encoding="utf-8")
                        with slot.lock:
                            slot.output_tokens += 1500
                            slot.committed_output_tokens = slot.output_tokens
                            slot.calls += 2
                            slot.passes += 1
                    with slot.lock:
                        slot.status = "done"
                        slot.exit_code = 0
                        slot.finished_at = now_iso
                        slot.finished_mono = time.monotonic()
                    if trigger_finish_check:
                        mgr._check_run_finished()

                with mock.patch.object(mgr, "_run_slot", side_effect=fake_run_slot):
                    mgr.start_run({
                        "count": 2,
                        "parallel": 2,
                        "mode": "hybrid",
                        "backend": "pi",
                        "model": "LocalWorker",
                        "auto_finalize": False,
                        "lead": {"backend": "codex", "model": "FrontierCoord"},
                    })
                    deadline = time.time() + 10.0
                    while mgr.running and time.time() < deadline:
                        time.sleep(0.05)

                self.assertFalse(mgr.running)
                self.assertEqual(mgr.phase, "done")
                self.assertEqual(mgr.hybrid_revisions_requested, 1)
                # Coordinator ran plan then review
                coord_calls = [c for c in calls_seen if c[1] == "coordinator"]
                self.assertEqual([c[2] for c in coord_calls], ["plan", "review"])
                # First world ran twice (Phase 1 + Phase 2b revision), second world ran once
                w0_calls = [c for c in calls_seen if c[0] == "medieval-castle"]
                w1_calls = [c for c in calls_seen if c[0] == "mediterranean-harbor"]
                self.assertEqual(len(w0_calls), 2)
                self.assertEqual(w0_calls[1][3], 1)
                self.assertEqual(len(w1_calls), 1)

                # Verify stats.py + sheet.py compile hybrid telemetry cleanly
                hyb_dir = mgr.run_dir
                ver_dir = hyb_dir / ".captures" / "run" / "verified"
                hero_dir = hyb_dir / ".captures" / "heroes"
                ver_dir.mkdir(parents=True, exist_ok=True)
                hero_dir.mkdir(parents=True, exist_ok=True)
                for wid in ("medieval-castle", "mediterranean-harbor"):
                    (ver_dir / f"{wid}.json").write_text(json.dumps({"count": 12000, "browser_errors": 0}), encoding="utf-8")
                    Image.new("RGB", (320, 180), (40, 80, 120)).save(hero_dir / f"{wid}.png")
                st = stats_mod.compile_stats(hyb_dir)
                self.assertEqual(st["mode"], "hybrid")
                self.assertEqual(st["model"], "FrontierCoord -> LocalWorker")
                self.assertEqual(st["hybrid"]["coordinator_model"], "FrontierCoord")
                self.assertEqual(st["hybrid"]["coordinator_tokens"], 600)
                self.assertEqual(st["hybrid"]["revisions_requested"], 1)
                self.assertGreater(st["hybrid"]["coordinator_share_pct"], 0.0)
                out_sheet = sheet.render_sheet(
                    stats_path=hyb_dir / "benchmark-stats.json",
                    heroes_dir=hero_dir,
                    out_path=hyb_dir / "contact-sheet.png",
                )
                self.assertTrue(out_sheet.is_file())
            finally:
                mgr.stop_all()

        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertIn('value="hybrid">hybrid (coordinator + workers)</option>', html_txt)
        self.assertIn("Hybrid Coordinator", html_txt)
        self.assertIn("coordinator-pane", html_txt)
        readme_txt = (catalog.ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Dejan Marjanović", readme_txt)
        self.assertIn("@djnmrjnvc", readme_txt)

    def test_poly_graphic_and_all_styles_mix_tracks_end_to_end(self):
        """Poly-Graphic (24 scenarios, 16 styles) and All-Styles Mix (24) prepare, verify SVG, tag, and render cleanly."""
        self.assertIn("poly", catalog.VALID_TRACKS)
        self.assertIn("mix", catalog.VALID_TRACKS)
        self.assertIn("graphic", catalog.VALID_KINDS)

        cat = catalog.load_catalog(catalog.ROOT)
        gfx = cat.get("graphic_worlds") or []
        mix = cat.get("mix_worlds_resolved") or catalog.resolve_mix_worlds(cat)
        self.assertEqual(len(gfx), 24)
        self.assertEqual(len(mix), 24)
        unique_styles = {w["style_id"] for w in gfx if w.get("style_id")}
        self.assertEqual(len(unique_styles), 24)
        for req_style in (
            "spiderverse_halftone_3d",
            "subsurface_jelly_3d",
            "gpu_particle_field",
            "chiaroscuro_oil_painting",
            "impressionist_impasto",
            "stained_glass_caustics",
            "claymation_stopmotion_3d",
            "ascii_ansi_art",
        ):
            self.assertIn(req_style, unique_styles)
        # All 24 mix items have unique style names and first 8 span all core disciplines
        self.assertEqual(len({w.get("style_name") for w in mix}), 24)
        mix8_kinds = {w["kind"] for w in mix[:8]}
        self.assertEqual(mix8_kinds, {"art", "iso", "graphic", "bitmap", "animation"})

        with tempfile.TemporaryDirectory() as td:
            tmp_root = Path(td)
            # 1) Poly-Graphic run coerces fixed-engine -> scratch and writes rendering-stack prompts
            poly_dir = prepare_run.prepare(
                "poly-4-test",
                "TestModel",
                worlds_count=4,
                parallel=2,
                mode="fixed-engine",
                track="poly",
                dest_root=tmp_root,
            )
            poly_cfg = json.loads((poly_dir / "tools" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(poly_cfg["mode"], "scratch")
            self.assertEqual(poly_cfg["track"], "poly")
            self.assertEqual(poly_cfg["kind"], "graphic")
            self.assertFalse((poly_dir / "src" / "frame.html").exists())
            self.assertEqual(len(poly_cfg["worlds"]), 4)
            prompt_md = (poly_dir / poly_cfg["worlds"][0] / "prompt.md").read_text(encoding="utf-8")
            self.assertIn("Rendering Stack", prompt_md)

            # 2) All-Styles Mix in Hybrid mode creates plan/ without voxel fixed-engine and preserves per-slot kinds
            mix_dir = prepare_run.prepare(
                "mix-8-hybrid",
                "LocalWorker",
                worlds_count=8,
                parallel=4,
                mode="hybrid",
                track="mix",
                coordinator_model="FrontierCoord",
                dest_root=tmp_root,
            )
            mix_cfg = json.loads((mix_dir / "tools" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(mix_cfg["mode"], "hybrid")
            self.assertEqual(mix_cfg["track"], "mix")
            self.assertTrue((mix_dir / "plan").is_dir())
            self.assertFalse((mix_dir / "src" / "frame.html").exists())
            mix_active = catalog.active_worlds(mix_dir)
            self.assertEqual({w["kind"] for w in mix_active}, {"art", "iso", "graphic", "bitmap", "animation"})

            # Worker & Coordinator prompts target <wid>/index.html in scratch-target hybrid mode
            w_prompt = arena.build_worker_prompt(mix_active[2], "hybrid", scratch_target=True)
            self.assertIn(f"{mix_active[2]['id']}/index.html", w_prompt)
            self.assertIn("window.__VOXEL_BENCH__", w_prompt)
            c_prompt = arena.build_hybrid_coordinator_plan_prompt(mix_active, kind="graphic", scratch_target=True)
            self.assertIn("<world-id>/index.html", c_prompt)

            # 3) Pure inline SVG scene (NO <canvas>) passes verify.py + capture.py + stats + sheet + judge tags
            svg_id = "svg-hanging-aqueduct"
            svg_dir = poly_dir / svg_id
            svg_dir.mkdir(parents=True, exist_ok=True)
            svg_html = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>SVG Test</title>
<style>html,body{margin:0;height:100%;overflow:hidden;background:#0e1726}svg{width:100vw;height:100vh;display:block}</style>
</head><body>
<svg id="scene" viewBox="0 0 1280 720" preserveAspectRatio="xMidYMid slice" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#1e3a5f"/><stop offset="100%" stop-color="#f6c28b"/></linearGradient>
    <pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse"><path d="M 40 0 L 0 0 0 40" fill="none" stroke="#ffffff22" stroke-width="1.5"/></pattern>
  </defs>
  <rect width="1280" height="720" fill="url(#sky)"/>
  <rect width="1280" height="720" fill="url(#grid)"/>
  <polygon points="640,140 940,310 640,480 340,310" fill="#d97757" stroke="#6b2d1b" stroke-width="3"/>
  <polygon points="340,310 640,480 640,560 340,390" fill="#b4533a" stroke="#6b2d1b" stroke-width="3"/>
  <polygon points="940,310 640,480 640,560 940,390" fill="#8c3a27" stroke="#6b2d1b" stroke-width="3"/>
  <circle id="wheel" cx="640" cy="310" r="78" fill="none" stroke="#38bdf8" stroke-width="14" stroke-dasharray="28 16"/>
  <rect id="boat" x="480" y="290" width="60" height="24" rx="6" fill="#fef3c7"/>
</svg>
<script>
const wheel = document.getElementById('wheel');
const boat = document.getElementById('boat');
let t = 0;
function loop() {
  t += 0.05;
  wheel.setAttribute('transform', 'rotate(' + ((t * 45) % 360) + ' 640 310)');
  boat.setAttribute('x', String(480 + Math.sin(t) * 90));
  requestAnimationFrame(loop);
}
requestAnimationFrame(loop);
window.__POLY_BENCH__ = { ready: true, count: 42, style: 'isometric_vector_svg', setHudVisible() {} };
</script></body></html>"""
            (svg_dir / "index.html").write_text(svg_html, encoding="utf-8")

            # Verify SVG + __POLY_BENCH__ support in browser scripts (live Chromium when socket access is allowed)
            verify_src = (catalog.ROOT / "tools" / "verify.py").read_text(encoding="utf-8")
            self.assertIn("document.querySelector('svg')", verify_src)
            self.assertIn("window.__POLY_BENCH__", verify_src)
            self.assertIn("canvas_loc.count() > 0", verify_src)
            film_src = (catalog.ROOT / "tools" / "film.py").read_text(encoding="utf-8")
            self.assertIn("__filmFrameWithBg", film_src)
            overlay_src = (catalog.ROOT / "tools" / "film_overlay.js").read_text(encoding="utf-8")
            self.assertIn("window.__filmFrameWithBg", overlay_src)

            import browserlib
            import verify as verify_mod
            try:
                with browserlib.browser(directory=poly_dir) as (b, url):
                    res = verify_mod.verify_scene(b, url, svg_id, "Hanging Aqueduct Garden (Inline SVG)")
                self.assertEqual(res["api"], "poly")
                self.assertEqual(res["rendered_voxels"], 42)
                self.assertEqual(res["browser_errors"], 0)
                self.assertIn("nonblank", res["checks"])
                self.assertIn("zero-errors", res["checks"])
            except Exception as exc:
                if "ERR_ACCESS_DENIED" not in str(exc):
                    raise

            # Verify judge tags & world_styles on both poly and mix runs
            for wid in poly_cfg["worlds"]:
                if not (poly_dir / wid / "index.html").is_file():
                    (poly_dir / wid / "index.html").write_text(svg_html, encoding="utf-8")
            for wid in mix_cfg["worlds"]:
                (mix_dir / wid / "index.html").write_text(svg_html, encoding="utf-8")

            poly_entry = judge.inspect_run_dir(poly_dir, "runs/poly-4-test")
            self.assertEqual(poly_entry["track"], "poly")
            self.assertIn("Poly-Graphic", poly_entry["tags"])
            self.assertIn("GLSL SDF Raymarching", poly_entry["tags"])
            self.assertEqual(poly_entry["world_styles"][svg_id], "Isometric Vector SVG")

            mix_entry = judge.inspect_run_dir(mix_dir, "runs/mix-8-hybrid")
            self.assertEqual(mix_entry["track"], "mix")
            self.assertIn("All-Styles Mix", mix_entry["tags"])
            self.assertEqual(mix_entry["world_styles"]["medieval-castle"], "Voxel Art")
            self.assertEqual(mix_entry["world_styles"]["new-york-city"], "SimCity 2000 Iso")
            self.assertEqual(mix_entry["world_styles"]["cyberpunk-alley"], "HD-2D Bitmap")

            # Verify stats + sheet + 3-frame animated contact-sheet.gif render cleanly for mix run
            import stats as stats_mod
            hero_dir = mix_dir / ".captures" / "heroes"
            hero_dir.mkdir(parents=True, exist_ok=True)
            for wid in mix_cfg["worlds"]:
                Image.new("RGB", (320, 180), (45, 70, 110)).save(hero_dir / f"{wid}.png")
                Image.new("RGB", (320, 180), (140, 80, 55)).save(hero_dir / f"{wid}-f2.jpg", quality=90)
                Image.new("RGB", (320, 180), (65, 130, 90)).save(hero_dir / f"{wid}-f3.jpg", quality=90)
            mix_stats = stats_mod.compile_stats(mix_dir)
            self.assertEqual(mix_stats["track"], "mix")
            self.assertIn("All-Styles Graphic Mix", mix_stats["benchmark"])
            out_sheet = sheet.render_sheet(
                stats_path=mix_dir / "benchmark-stats.json",
                heroes_dir=hero_dir,
                out_path=mix_dir / "contact-sheet.png",
            )
            self.assertTrue(out_sheet.is_file())
            out_gif = mix_dir / "contact-sheet.gif"
            self.assertTrue(out_gif.is_file())
            with Image.open(out_gif) as gimg:
                self.assertTrue(getattr(gimg, "is_animated", False))
                self.assertEqual(getattr(gimg, "n_frames", 1), 3)
                gimg.seek(0)
                f0 = gimg.convert("RGB").tobytes()
                gimg.seek(1)
                f1 = gimg.convert("RGB").tobytes()
                gimg.seek(2)
                f2 = gimg.convert("RGB").tobytes()
                self.assertNotEqual(f0, f1)
                self.assertNotEqual(f1, f2)
            art_scan = arena._scan_run_artifacts(mix_dir)
            self.assertTrue(art_scan["contact_sheet_gif"])

        html_txt = arena.ARENA_HTML.read_text(encoding="utf-8")
        self.assertIn(".field.hidden { display: none !important; }", html_txt)
        self.assertIn('setFieldVisible(isoCityField, track === "iso");', html_txt)
        self.assertIn('setFieldVisible(isoSizeField, track === "iso");', html_txt)
        self.assertIn('value="poly">Poly-Graphic (24 · 24 Styles)</option>', html_txt)
        self.assertIn('value="mix">All-Styles Mix (24)</option>', html_txt)
        readme_txt = (catalog.ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("beamster", readme_txt)
        self.assertIn("beamivalice/poly-graphic-bench", readme_txt)


if __name__ == "__main__":
    unittest.main()
