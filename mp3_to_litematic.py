# -*- coding: utf-8 -*-
"""MP3 -> Litematica 音符盒音乐机投影生成器。

用法：
  1) 双击“一键生成投影.bat”：自动处理“放入MP3”文件夹中的所有 MP3。
  2) 把 MP3 文件直接拖到“一键生成投影.bat”上，或命令行：
     python mp3_to_litematic.py song.mp3 [--bpm 75] [--start 0] [--duration 0] [--polyphony 4]
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

# 统一 UTF-8 输出，避免 Windows 控制台中文乱码
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

TOOL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOL_DIR))


def ensure_dependencies():
    """首次在新机器上运行时自动补齐缺少的 Python 包。"""
    deps = {
        "numpy": "numpy",
        "scipy": "scipy",
        "soundfile": "soundfile",
        "librosa": "librosa",
        "pretty_midi": "pretty_midi",
        "onnxruntime": "onnxruntime",
        "mir_eval": "mir_eval",
        "resampy": "resampy",
        "litemapy": "litemapy",
        "nbtlib": "nbtlib",
        "mido": "mido",
    }
    missing = []
    for mod, pip_name in deps.items():
        try:
            __import__(mod)
        except ImportError:
            missing.append(pip_name)
    if missing:
        print(f"[初始化] 检测到缺少依赖包，正在自动安装：{', '.join(missing)}")
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])
    # 避免 basic_pitch 打印无关后端的 warning
    import logging
    logging.getLogger().setLevel(logging.ERROR)


ensure_dependencies()

import numpy as np
import circuit_core
from circuit_core import CircuitBuilder, map_pitch_to_notebox, MAX_POLYPHONY


def merge_sustained_notes(note_events, max_gap_s=0.08):
    """同一音高且间隔极短的相邻片段视为同一次延音，避免持续音被反复敲成机关枪。"""
    by_pitch = {}
    for st, en, pitch, amp, *_ in note_events:
        pitch = int(pitch)
        by_pitch.setdefault(pitch, []).append([float(st), float(en), float(amp)])
    merged = []
    for pitch, segs in by_pitch.items():
        segs.sort(key=lambda s: s[0])
        cur = None
        for s in segs:
            if cur is None:
                cur = list(s)
            elif s[0] - cur[1] <= max_gap_s and s[0] <= cur[1] + max_gap_s:
                # 重叠或紧挨着的同音高片段：若新片段是极短重叠尾巴则延长，若是较长新起音则保留
                if s[0] < cur[1] - 0.02:
                    cur[1] = max(cur[1], s[1])
                    cur[2] = max(cur[2], s[2])
                else:
                    merged.append((cur[0], cur[1], pitch, cur[2]))
                    cur = list(s)
            else:
                merged.append((cur[0], cur[1], pitch, cur[2]))
                cur = list(s)
        if cur is not None:
            merged.append((cur[0], cur[1], pitch, cur[2]))
    merged.sort(key=lambda x: x[0])
    return merged


def notes_to_lanes_rt(note_events, t_start, t_end, q_rt, polyphony, max_rest_rt=30):
    """将转录音符按 16 分网格（每格 q_rt 个红石刻）量化为电路 lanes_rt。
    1 红石刻 (RT) = 2 game ticks = 0.1 秒（正常 20 TPS）。
    q_rt=2 -> 16 分音符 = 0.2 秒 -> 75 BPM；q_rt=3 -> 50 BPM。
    相邻非空时间格间隔至少 2 RT，保证扇出与中继器时序干净。
    """
    step_rt = max(2, int(q_rt))
    grid_rt = step_rt  # 一个 16 分格对应的整数 RT 数
    buckets = {}
    for st, en, pitch, amp in note_events:
        if st >= t_end or en <= t_start:
            continue
        if pitch < 24 or pitch > 108:
            continue
        t_rel = max(0.0, st - t_start)
        # 量化到 16 分网格：grid_index * step_rt
        g = int(round(t_rel / 0.1 / grid_rt))
        t_rt = g * step_rt
        buckets.setdefault(t_rt, set()).add(int(pitch))

    if not buckets:
        return [], step_rt

    # 合并间隔 < 2 RT 的相邻桶（仅非网格吸附产生的微小碰撞会发生）
    keys = sorted(buckets.keys())
    merged_buckets = {}
    last_k = None
    for k in keys:
        if last_k is not None and k - last_k < 2:
            merged_buckets[last_k] |= buckets[k]
        else:
            merged_buckets[k] = set(buckets[k])
            last_k = k

    keys = sorted(merged_buckets.keys())
    t0 = keys[0]
    items_per_key = {}
    for k in keys:
        items_map = {}
        for m in sorted(merged_buckets[k]):
            inst, nv, mm = map_pitch_to_notebox(m)
            items_map[(inst, nv)] = (inst, nv, mm)
        items = list(items_map.values())
        if len(items) > polyphony:
            by_m = sorted(items, key=lambda x: x[2])
            keep = by_m[:1] + by_m[-(polyphony - 1):] if polyphony > 1 else by_m[-1:]
            seen, uniq = set(), []
            for it in keep:
                if (it[0], it[1]) not in seen:
                    seen.add((it[0], it[1]))
                    uniq.append(it)
            items = uniq
        items.sort(key=lambda x: x[2])
        items_per_key[k] = items

    raw_ts = [k - t0 for k in keys]
    out_lanes = []
    cur = 0
    prev_raw = 0
    for idx, rt in enumerate(raw_ts):
        if idx > 0:
            gap = min(max_rest_rt, max(2, rt - prev_raw))
            cur += gap
        out_lanes.append((cur, items_per_key[keys[idx]]))
        prev_raw = rt
    return out_lanes, step_rt


def write_preview_midi(lanes_rt, step_rt, midi_path):
    """把最终量化编排写成参考 MIDI（与实际音符盒演奏节奏一致），方便试听。"""
    import mido
    midi = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    # 16 分音符时长 = step_rt * 0.1 秒 -> 四分音符 = step_rt * 0.4 秒
    bpm = 60.0 / (step_rt * 0.4)
    tempo = mido.bpm2tempo(bpm)
    track.append(mido.MetaMessage("set_tempo", tempo=tempo, time=0))

    # 收集所有音符事件（t_rt, pitch, on/off）后按 tick 排序
    events = []
    for t_rt, items in lanes_rt:
        for inst, nv, mm in items:
            t_tick = int(round((t_rt / step_rt) * 120))
            events.append((t_tick, 1, mm))
            events.append((t_tick + 110, 0, mm))
    events.sort(key=lambda e: (e[0], e[1]))
    last_t = 0
    for t, typ, mm in events:
        dt = max(0, t - last_t)
        if typ == 1:
            track.append(mido.Message("note_on", note=int(mm), velocity=85, time=dt))
        else:
            track.append(mido.Message("note_off", note=int(mm), velocity=0, time=dt))
        last_t = t
    midi.save(str(midi_path))


def process_one(mp3_path, model, args):
    import basic_pitch.inference as inf

    mp3_path = Path(mp3_path).resolve()
    out_dir = Path(args.output_dir).resolve() if args.output_dir else (TOOL_DIR / "生成结果")
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = mp3_path.stem
    safe_name = "".join(c for c in stem if c not in '<>:"/\\|?*').strip() or "music"

    print("\n" + "=" * 64)
    print(f"[处理中] {mp3_path.name}")
    t0 = time.time()
    _, _, raw_events = inf.predict(
        mp3_path,
        model_or_model_path=model,
        onset_threshold=args.onset_threshold,
        frame_threshold=args.frame_threshold,
        minimum_note_length=args.min_note_length,
        minimum_frequency=50.0,
        maximum_frequency=1250.0,
        multiple_pitch_bends=False,
        melodia_trick=True,
    )
    print(f"[扒谱完成] 原始音符片段 {len(raw_events)} 个，耗时 {time.time() - t0:.1f}s")

    merged = merge_sustained_notes(raw_events)
    t_start = max(0.0, float(args.start))
    t_end = (t_start + float(args.duration)) if args.duration and args.duration > 0 else float("inf")
    # 根据 BPM 计算 16 分格对应的红石刻数（1 RT = 0.1s）
    q_rt = max(2, int(round(150.0 / float(args.bpm))))
    actual_bpm = 150.0 / q_rt

    lanes_rt, step_rt = notes_to_lanes_rt(merged, t_start, t_end, q_rt, args.polyphony)
    if not lanes_rt:
        print(f"[跳过] {mp3_path.name} 在选定时间段内未识别到有效音符。")
        return None

    last_t_rt = lanes_rt[-1][0]
    music_seconds = round(last_t_rt * 0.1, 1)

    cb = CircuitBuilder(y_base=0, z_lo=20, d_span=160)
    box = cb.build(lanes_rt)
    litematic_path = out_dir / f"{safe_name}_音符盒.litematic"
    meta = circuit_core.save_litematic_from_circuit(
        cb, litematic_path, name=safe_name, author="MP3 NoteBox Generator"
    )
    midi_path = out_dir / f"{safe_name}_扒谱预览.mid"
    write_preview_midi(lanes_rt, step_rt, midi_path)

    info_path = out_dir / f"{safe_name}_使用说明.txt"
    lv = meta["lever_local"]
    info_text = (
        f"文件：{litematic_path.name}\n"
        f"来源音频：{mp3_path.name}\n"
        f"尺寸 (X × Y × Z)：{meta['size'][0]} × {meta['size'][1]} × {meta['size'][2]} 格\n"
        f"音符盒总数：{meta['note_blocks']} 个（钢琴 harp {meta['inst_counts'].get('harp', 0)} / "
        f"贝斯 bass {meta['inst_counts'].get('bass', 0)} / 笛子 flute {meta['inst_counts'].get('flute', 0)}）\n"
        f"电路层数：{meta['layers']} 层，非空气方块共 {meta['total_blocks']} 个\n"
        f"演奏速度：{actual_bpm:.1f} BPM，纯音乐时长约 {music_seconds:.1f} 秒（拉杆打开后约 0.8 秒起奏）\n\n"
        f"【拉杆位置】以投影包围盒最小角为 (0,0,0)，拉杆相对偏移为 ({lv[0]}, {lv[1]}, {lv[2]})。\n"
        f"（在结构最底层上方 1 格的最边缘那排，下方有白色混凝土底座。）\n\n"
        f"【操作】\n"
        f"1. 把 .litematic 放入 .minecraft/schematics/，用 Litematica (M 键) 加载粘贴。\n"
        f"2. 站在结构附近保证所有区块加载（或 /forceload 框住投影区域）。\n"
        f"3. 右键拉杆打开 (ON) 开始播放；播完后电路自动归零。\n"
        f"4. 重播：先右键关掉拉杆 (OFF)，再右键打开 (ON)。\n"
        f"5. 不要右键电路中的音符盒（会改音高跑调），不要拆下方垫块。\n"
    )
    info_path.write_text(info_text, encoding="utf-8")

    print(f"[成功] 已生成：{litematic_path}")
    print(f"        参考 MIDI：{midi_path.name}")
    print(f"        尺寸 {meta['size'][0]}×{meta['size'][1]}×{meta['size'][2]}，音符盒 {meta['note_blocks']} 个，"
          f"约 {actual_bpm:.0f} BPM / {music_seconds:.1f} 秒")
    print(f"        拉杆相对偏移：{lv}（右键 ON 播放，播完后 OFF 再 ON 重播）")
    return litematic_path


def find_input_files(args_inputs):
    exts = {".mp3", ".wav", ".flac", ".ogg"}
    if args_inputs:
        files = []
        for s in args_inputs:
            p = Path(s)
            if p.is_dir():
                files.extend(sorted(p.iterdir()))
            else:
                files.append(p)
        return [p.resolve() for p in files if p.is_file() and p.suffix.lower() in exts]

    in_dir = TOOL_DIR / "放入MP3"
    in_dir.mkdir(exist_ok=True)
    files = sorted(p for p in in_dir.iterdir() if p.is_file() and p.suffix.lower() in exts)
    if not files:
        # 兼容用户直接把 MP3 放在工具根目录的情况
        files = sorted(p for p in TOOL_DIR.iterdir() if p.is_file() and p.suffix.lower() == ".mp3")
    return [p.resolve() for p in files]


def main():
    parser = argparse.ArgumentParser(description="MP3 自动生成 Litematica 音符盒投影")
    parser.add_argument("inputs", nargs="*", help="MP3 文件路径（可多个或拖入 bat）；留空则扫描 放入MP3 文件夹")
    parser.add_argument("--bpm", type=float, default=75.0, help="目标演奏速度（默认 75，自动对齐到精确红石刻网格）")
    parser.add_argument("--start", type=float, default=0.0, help="从音频第几秒开始（默认 0）")
    parser.add_argument("--duration", type=float, default=0.0, help="截取秒数（默认 0 表示整首）")
    parser.add_argument("--polyphony", type=int, default=4, help="同一时刻最多音符数 1-4（默认 4）")
    parser.add_argument("--onset-threshold", type=float, default=0.5, help="Basic Pitch 起音阈值（默认 0.5，漏音多可调低到 0.4）")
    parser.add_argument("--frame-threshold", type=float, default=0.3, help="Basic Pitch 帧阈值（默认 0.3）")
    parser.add_argument("--min-note-length", type=float, default=127.7, help="最短识别音符毫秒数（默认 127.7）")
    parser.add_argument("--output-dir", type=str, default=None, help="输出目录（默认工具下的 生成结果）")
    args = parser.parse_args()
    args.polyphony = max(1, min(MAX_POLYPHONY, args.polyphony))

    files = find_input_files(args.inputs)
    if not files:
        print("未找到 MP3 文件！请把 .mp3 放进本目录下的「放入MP3」文件夹，或把 MP3 拖到 bat 文件上。")
        return 2

    print(f"共发现 {len(files)} 个音频文件待处理。首次运行模型初始化约需几秒...")
    from basic_pitch.inference import Model
    model_path = TOOL_DIR / "basic_pitch" / "saved_models" / "icassp_2022" / "nmp.onnx"
    model = Model(model_path)

    ok, fail = 0, 0
    for f in files:
        try:
            r = process_one(f, model, args)
            if r:
                ok += 1
            else:
                fail += 1
        except Exception as e:
            fail += 1
            import traceback
            print(f"[失败] {f.name}: {e}")
            traceback.print_exc()

    print("\n" + "=" * 64)
    print(f"全部处理完毕：成功 {ok} 个，失败/跳过 {fail} 个。输出目录：{args.output_dir or (TOOL_DIR / '生成结果')}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
