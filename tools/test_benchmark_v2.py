"""Tests for N-world catalog, configurable parallelism, benchmark modes, telemetry, sheet/film scaling, and blind judge."""

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import arena
import catalog
import film
import judge
import prepare_run
import sheet
import stats


class CatalogAndPrepareTests(unittest.TestCase):
    def test_catalog_tiers_and_defaults(self):
        cat = catalog.load_catalog()
        self.assertEqual(cat["default_worlds"], 16)
        self.assertEqual(cat["default_parallel"], 16)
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

    def test_prepare_default_16_and_custom_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Default: 16 worlds, 16 parallel, scratch mode
            dest16 = prepare_run.prepare("test-16w", "TestModel", dest_root=tmp)
            cfg16 = json.loads((dest16 / "tools" / "run.json").read_text())
            self.assertEqual(cfg16["world_count"], 16)
            self.assertEqual(cfg16["parallel_agents"], 16)
            self.assertEqual(cfg16["mode"], "scratch")
            self.assertEqual(len(cfg16["worlds"]), 16)
            for wid in cfg16["worlds"]:
                self.assertTrue((dest16 / wid / "prompt.md").is_file())
            self.assertFalse((dest16 / "src" / "engine.js").exists())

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
                            a_side: {"prompt_fidelity": 5, "composition": 4},
                            b_side: {"prompt_fidelity": 3, "composition": 3},
                        },
                    }
                )
            summary = judge.score_ballots(manifest, [{"votes": votes}])
            self.assertEqual(summary["total_votes"], 3)
            self.assertEqual(summary["runs"]["run-a"]["wins"], 3)
            self.assertEqual(summary["runs"]["run-a"]["win_rate"], 1.0)
            self.assertEqual(summary["runs"]["run-a"]["rubric_mean"]["prompt_fidelity"], 5.0)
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

        # Command builder for all supported backends
        world = {"id": "medieval-castle", "title": "Medieval Castle"}
        for backend in ("agy", "codex", "pi", "claude"):
            cmd = arena.build_command(backend, "do work", world, "/tmp/run", model="m1")
            self.assertEqual(cmd[0], backend)
            self.assertIn("do work", cmd)
        custom = arena.build_command("custom", "hi", world, "/tmp/r", model="m1", custom_cmd="runner --w {world} --m {model} {prompt}")
        self.assertEqual(custom, ["runner", "--w", "medieval-castle", "--m", "m1", "hi"])

        # Pi with dedicated --provider, --model, and --thinking
        pi_cmd = arena.build_command("pi", "build castle", world, "/tmp/r", model="deepseek-v4.1-flash-1214", provider="dgx-spark", thinking="high")
        self.assertEqual(
            pi_cmd,
            ["pi", "--mode", "json", "--provider", "dgx-spark", "--model", "deepseek-v4.1-flash-1214", "--thinking", "high", "build castle"],
        )

        # Agy with --model and --effort (and no duplicate --effort if model slug or name already encodes it)
        agy_cmd = arena.build_command("agy", "build castle", world, "/tmp/r", model="Gemini 4 Neon", effort="xhigh")
        self.assertEqual(
            agy_cmd,
            ["agy", "-p", "build castle", "--output-format", "stream-json", "--model", "Gemini 4 Neon", "--effort", "xhigh"],
        )
        agy_cmd2 = arena.build_command("agy", "build castle", world, "/tmp/r", model="gemini-4-neon-low", effort="low")
        self.assertEqual(
            agy_cmd2,
            ["agy", "-p", "build castle", "--output-format", "stream-json", "--model", "gemini-4-neon-low"],
        )

        # Parsing tab-separated `agy models` output cleanly extracts slugs + per-effort mapping
        parsed_entries = arena._parse_agy_models_output(
            "gemini-4-neon-low\tGemini 4 Neon (Low)\ngemini-4-neon-high\tGemini 4 Neon (High)\norchestrator-neon\tOrchestrator (Neon)\n"
        )
        grouped = arena._group_agy_models(parsed_entries)
        by_id = {m["id"]: m for m in grouped}
        self.assertEqual(by_id["Gemini 4 Neon"]["effort_slugs"]["low"], "gemini-4-neon-low")
        self.assertEqual(by_id["Gemini 4 Neon"]["effort_slugs"]["high"], "gemini-4-neon-high")
        self.assertEqual(by_id["Orchestrator (Neon)"]["default_slug"], "orchestrator-neon")
        self.assertEqual(by_id["Orchestrator (Neon)"]["efforts"], [])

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
            plan = mgr._build_postproc_plan(dest, include_film=True, film_jobs=2)
            names = [name for name, _, _ in plan]
            self.assertEqual(names, ["build", "verify", "capture", "stats", "sheet", "film", "gallery", "index"])
            film_cmd = dict((n, c) for n, c, _ in plan)["film"]
            self.assertIn("--reel", film_cmd)
            self.assertIn("2", film_cmd)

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

        # Verify 24-agent launch works cleanly across all 24 catalog worlds
        mgr.start_run({"count": 24, "backend": "demo", "mode": "fixed-engine", "model": "TestCluster24"})
        snap24 = mgr.aggregate_snapshot(include_logs=False)
        mgr.stop_all()
        self.assertEqual(snap24["world_count"], 24)
        self.assertEqual(snap24["agents"][-1]["id"], "bioluminescent-cavern")

        # Start 6 parallel demo agents and verify live aggregated tok/s > 0
        import time

        mgr.start_run({"count": 6, "backend": "demo", "mode": "fixed-engine", "model": "TestCluster"})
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
            md = catalog.prompt_markdown(w, "creative")
            self.assertIn("(Creative)", md)
            self.assertIn(cre, md)
        with self.assertRaises(ValueError):
            catalog.world_prompt(cat["worlds"][0], "bogus")

    def test_prepare_creative_overrides_existing_standard_prompt_md(self):
        cat_by_id = {w["id"]: w for w in catalog.load_catalog()["worlds"]}
        with tempfile.TemporaryDirectory() as tmp:
            dest = prepare_run.prepare(
                "creative-run",
                "CreativeModel",
                worlds_count=24,
                parallel=16,
                mode="fixed-engine",
                prompt_style="creative",
                dest_root=tmp,
            )
            cfg = json.loads((dest / "tools" / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["prompt_style"], "creative")
            self.assertEqual(cfg["mode"], "fixed-engine")
            start_md = (dest / "START.md").read_text(encoding="utf-8")
            self.assertIn("`creative`", start_md)

            # Tier 1 world (has standard prompt.md in ROOT) AND Tier 3 world must both get creative prompt
            for wid in ("medieval-castle", "alpine-village", "venetian-canal", "bioluminescent-cavern"):
                txt = (dest / wid / "prompt.md").read_text(encoding="utf-8")
                self.assertIn(cat_by_id[wid]["prompt_creative"], txt)
                self.assertNotIn(cat_by_id[wid]["prompt"], txt)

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


if __name__ == "__main__":
    unittest.main()
