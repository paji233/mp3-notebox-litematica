# -*- coding: utf-8 -*-
"""音符盒红石电路离线生成核心（无需 Minecraft 服务端）。
拓扑已在 1.21.4 原版服务端全曲实测验证（多轮播放 0 漏音、0 多音、节奏精确同步）。
"""
from pathlib import Path

H_FLOOR = 4
MAX_POLYPHONY = 4

# 乐器与底部垫块映射（均经服务端实测确认）：
# harp -> dirt (note = midi - 54, 0..24)
# bass -> oak_planks (note = midi - 30, 0..24)
# flute -> clay (note = midi - 66, 0..24)


def split_delays(dt_rt):
    """把整数红石刻 dt_rt 拆成若干个 1..4，使延迟之和精确等于 dt_rt。"""
    dt_rt = int(dt_rt)
    if dt_rt < 1:
        raise ValueError(f"dt_rt 必须 >= 1，当前为 {dt_rt}")
    n = (dt_rt + 3) // 4
    delays, rem, slots = [], dt_rt, n
    for _ in range(n):
        v = min(4, rem - (slots - 1))
        delays.append(v)
        rem -= v
        slots -= 1
    return delays


def map_pitch_to_notebox(midi):
    """把任意 MIDI 音高映射到音符盒乐器与 0..24 音高值（八度折叠到可用音域）。"""
    m = int(midi)
    if m < 54:
        mm = m
        while mm < 30:
            mm += 12
        while mm > 54:
            mm -= 12
        return ("bass", mm - 30, mm)
    if m <= 78:
        return ("harp", m - 54, m)
    mm = m
    while mm > 90:
        mm -= 12
    while mm < 79:
        mm += 12
    return ("flute", mm - 66, mm)


class CircuitBuilder:
    def __init__(self, y_base=0, z_lo=20, d_span=160):
        self.blocks = {}       # (x,y,z) -> (block_id, props_dict)
        self.y_base = y_base   # 底层地板高度（内部相对坐标，导出 .litematic 时归零）
        self.z_lo = z_lo
        self.d_span = d_span
        self.expected = {}     # 音符盒坐标 -> (t_rt, inst, note_val, midi)
        self.lever_pos = None

    def setb(self, x, y, z, bid, **props):
        self.blocks[(x, y, z)] = (bid, {k: str(v) for k, v in props.items()})

    def getb(self, x, y, z):
        return self.blocks.get((x, y, z))

    def add_note_block(self, x, y, z, inst, nv, midi, t_rt):
        floor = {"harp": "dirt", "bass": "oak_planks", "flute": "clay"}[inst]
        self.setb(x, y - 1, z, f"minecraft:{floor}")
        self.setb(x, y, z, "minecraft:note_block", note=str(nv), instrument=inst, powered="false")
        self.expected[(x, y, z)] = (t_rt, inst, nv, midi)

    def add_repeater(self, x, y, z, facing, delay):
        self.setb(x, y, z, "minecraft:repeater", facing=facing, delay=str(delay),
                  powered="false", locked="false")

    def add_dust(self, x, y, z):
        self.setb(x, y, z, "minecraft:redstone_wire", power="0")

    def finalize_support(self):
        to_add = []
        for (x, y, z), (bid, props) in list(self.blocks.items()):
            if bid in ("minecraft:repeater", "minecraft:redstone_wire",
                       "minecraft:lever", "minecraft:redstone_wall_torch"):
                below = (x, y - 1, z)
                if below not in self.blocks:
                    to_add.append((x, y - 1, z))
        for x, y, z in to_add:
            self.setb(x, y, z, "minecraft:white_concrete")

    def add_fanout(self, ry, z_j, s, items, t_rt):
        self.setb(0, ry, z_j, "minecraft:white_concrete")
        self.add_repeater(1, ry, z_j, "west", 1)
        max_x = 4 + 2 * (len(items) - 1) if items else 2
        for x in range(2, max_x + 1):
            self.add_dust(x, ry, z_j)
        bf = "north" if s == 1 else "south"
        for k, (inst, nv, midi) in enumerate(items[:MAX_POLYPHONY]):
            xb = 4 + 2 * k
            self.add_repeater(xb, ry, z_j + s, bf, 1)
            self.add_note_block(xb, ry, z_j + 2 * s, inst, nv, midi, t_rt)

    def add_spine_gap(self, ry, z_j, z_next, s, dt_rt):
        span = int(round((z_next - z_j) * s))
        n_slots = span - 1
        delays = split_delays(dt_rt)
        n_rep = len(delays)
        if n_rep > n_slots:
            raise ValueError(f"跨度 span={span} 不足以容纳 {n_rep} 个中继器 (dt={dt_rt} RT)")
        facing = "north" if s == 1 else "south"
        dust_cnt = n_slots - n_rep
        for k in range(1, dust_cnt + 1):
            self.add_dust(0, ry, z_j + s * k)
        for i, d in enumerate(delays):
            self.add_repeater(0, ry, z_j + s * (dust_cnt + 1 + i), facing, d)

    def add_bridge(self, ry_prev, ry_next, z_b, s_next, dt_rt):
        delays = split_delays(dt_rt)
        n_rep = len(delays)
        facing = "north" if s_next == 1 else "south"
        for idx, d in enumerate(delays):
            k = n_rep - idx
            self.add_repeater(0, ry_next, z_b - s_next * k, facing, d)
        dust_x, dust_y, dust_z = 0, ry_next, z_b - s_next * (n_rep + 1)
        self.add_dust(dust_x, dust_y, dust_z)

        path = [(-1, ry_prev, z_b)]
        step_dir = 1 if (dust_z - z_b) >= 0 else -1
        for k in range(1, H_FLOOR + 1):
            path.append((-1, ry_prev + k, z_b + step_dir * k))
        top_y = ry_next
        if path[-1][0] != dust_x:
            path.append((dust_x, top_y, path[-1][2]))
        cur_z = path[-1][2]
        sgn = 1 if dust_z > cur_z else -1
        while cur_z != dust_z:
            cur_z += sgn
            path.append((dust_x, top_y, cur_z))
        for x, y, z in path:
            self.setb(x, y, z, "minecraft:redstone_wire", power="0")
            below = (x, y - 1, z)
            if below not in self.blocks:
                self.setb(x, y - 1, z, "minecraft:white_concrete")

    def build(self, lanes_rt):
        """lanes_rt: [(t_rt, items), ...]，t_rt 为相对第一拍的整数红石刻时刻（递增且相邻差 >= 2）。"""
        lanes_rt = sorted(lanes_rt, key=lambda x: x[0])
        z_lo, z_hi = self.z_lo, self.z_lo + self.d_span

        min_spans = []
        for i, (t_rt, items) in enumerate(lanes_rt):
            if i + 1 < len(lanes_rt):
                dt = int(lanes_rt[i + 1][0] - t_rt)
                n_rep = len(split_delays(dt))
                min_spans.append(max(4, n_rep + 1))
            else:
                min_spans.append(4)

        groups, cur, cur_sum = [], [], 0
        for i, lane in enumerate(lanes_rt):
            if cur:
                gap_need = min_spans[i - 1]
                if cur_sum + gap_need > self.d_span:
                    groups.append(cur)
                    cur, cur_sum = [i], 0
                    continue
                cur.append(i)
                cur_sum += gap_need
            else:
                cur, cur_sum = [i], 0
        if cur:
            groups.append(cur)
        self.groups = groups

        for li, grp in enumerate(groups):
            s = 1 if li % 2 == 0 else -1
            z_start = z_lo if s == 1 else z_hi
            ry = self.y_base + 1 + li * H_FLOOR
            internal_mins = [min_spans[gi] for gi in grp[:-1]]
            s_min = sum(internal_mins)
            if s_min > self.d_span:
                raise ValueError("分组跨度计算异常")
            extra = self.d_span - s_min
            spans = [ms + extra // len(internal_mins) + (1 if j < extra % len(internal_mins) else 0)
                     for j, ms in enumerate(internal_mins)] if internal_mins else []

            zs = [z_start]
            for sp in spans:
                zs.append(zs[-1] + s * sp)
            if zs[-1] != (z_hi if s == 1 else z_lo):
                raise ValueError("层首尾坐标对齐失败")

            for idx_in_grp, gi in enumerate(grp):
                t_rt, items = lanes_rt[gi]
                self.add_fanout(ry, zs[idx_in_grp], s, items, t_rt)
                if idx_in_grp + 1 < len(grp):
                    dt = int(lanes_rt[grp[idx_in_grp + 1]][0] - t_rt)
                    self.add_spine_gap(ry, zs[idx_in_grp], zs[idx_in_grp + 1], s, dt)

            if li == 0:
                # 上升沿脉冲限幅启动器（无观察者，粘贴后零自启）
                ox, oz = -6, z_start - 9
                self.setb(ox, ry, oz, "minecraft:lever", face="floor", facing="north", powered="false")
                self.lever_pos = (ox, ry, oz)
                self.add_repeater(ox, ry, oz + 1, "north", 1)
                self.setb(ox, ry, oz + 2, "minecraft:white_concrete")
                self.add_repeater(ox - 1, ry, oz + 2, "east", 1)
                self.setb(ox - 2, ry, oz + 2, "minecraft:white_concrete")
                self.setb(ox - 2, ry, oz + 3, "minecraft:redstone_wall_torch", facing="south", lit="true")
                self.add_dust(ox + 1, ry, oz + 2)
                self.add_repeater(ox + 2, ry, oz + 2, "west", 4)
                self.add_dust(ox + 3, ry, oz + 2)
                self.setb(ox + 6, ry, oz + 5, "minecraft:white_concrete")
                self.setb(ox + 6, ry, oz + 6, "minecraft:redstone_wall_torch", facing="south", lit="false")
                self.add_repeater(ox + 5, ry, oz + 5, "west", 1)
                self.add_repeater(ox + 6, ry, oz + 4, "north", 1)
                self.add_dust(ox - 2, ry, oz + 4)
                for dx in range(-2, 5):
                    self.add_dust(ox + dx, ry, oz + 5)
                for dx in (4, 5, 6):
                    self.add_dust(ox + dx, ry, oz + 2)
                self.add_dust(ox + 6, ry, oz + 3)
                self.add_dust(ox + 6, ry, oz + 7)
                self.add_repeater(0, ry, z_start - 1, "north", 1)
            else:
                prev_grp = groups[li - 1]
                prev_last_t_rt = lanes_rt[prev_grp[-1]][0]
                prev_z_end = z_hi if (li - 1) % 2 == 0 else z_lo
                prev_ry = self.y_base + 1 + (li - 1) * H_FLOOR
                dt_b = int(lanes_rt[grp[0]][0] - prev_last_t_rt)
                self.add_bridge(prev_ry, ry, prev_z_end, s, dt_b)

        self.finalize_support()
        xs = [p[0] for p in self.blocks]
        ys = [p[1] for p in self.blocks]
        zs = [p[2] for p in self.blocks]
        self.box = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
        return self.box


def compute_offline_states(cb):
    """离线计算所有方块的精确静止 BlockState 属性（含原版红石粉连接状态算法）。"""
    out = {p: (bid, dict(pr)) for p, (bid, pr) in cb.blocks.items()}
    SOLID = {"minecraft:white_concrete", "minecraft:dirt", "minecraft:oak_planks", "minecraft:clay"}
    COND = SOLID | {"minecraft:note_block"}
    DIRS = {"north": (0, -1), "south": (0, 1), "east": (1, 0), "west": (-1, 0)}
    OPP = {"north": "south", "south": "north", "east": "west", "west": "east"}

    def bid_at(p):
        return out[p][0] if p in out else "minecraft:air"

    def is_sturdy(p):
        return bid_at(p) in SOLID

    def is_cond(p):
        return bid_at(p) in COND

    def is_rw(p):
        return bid_at(p) == "minecraft:redstone_wire"

    def should_connect_to(p, dname):
        b = out.get(p)
        if not b:
            return False
        bid, pr = b
        if bid == "minecraft:redstone_wire":
            return True
        if bid == "minecraft:repeater":
            f = pr["facing"]
            return dname is not None and (f == dname or OPP[f] == dname)
        if "torch" in bid:
            return dname is not None
        return False

    def get_conn_side(x, y, z, dname, bl):
        dx, dz = DIRS[dname]
        nx, ny, nz = x + dx, y, z + dz
        nb = bid_at((nx, ny, nz))
        if bl:
            flag1 = (nb == "minecraft:redstone_wire") or is_sturdy((nx, ny, nz))
            if flag1 and is_rw((nx, ny + 1, nz)):
                return "up" if is_sturdy((nx, ny, nz)) else "side"
        if should_connect_to((nx, ny, nz), dname) or is_cond((nx, ny, nz)) or is_rw((nx, ny - 1, nz)):
            return "side"
        return "none"

    for p, (bid, pr) in out.items():
        x, y, z = p
        if bid == "minecraft:redstone_wire":
            pr["power"] = "0"
            bl = not is_cond((x, y + 1, z))
            st = {d: get_conn_side(x, y, z, d, bl) for d in DIRS}
            n_c, s_c = st["north"] != "none", st["south"] != "none"
            e_c, w_c = st["east"] != "none", st["west"] != "none"
            ns_none, ew_none = not n_c and not s_c, not e_c and not w_c
            if not w_c and ns_none:
                st["west"] = "side"
            if not e_c and ns_none:
                st["east"] = "side"
            if not n_c and ew_none:
                st["north"] = "side"
            if not s_c and ew_none:
                st["south"] = "side"
            if st["east"] == "none" and st["west"] == "none":
                if st["south"] == "up" and st["north"] == "none":
                    st["north"] = "side"
                if st["north"] == "up" and st["south"] == "none":
                    st["south"] = "side"
            pr.update(st)
        elif bid in ("minecraft:repeater", "minecraft:note_block", "minecraft:lever"):
            pr["powered"] = "false"
        elif bid == "minecraft:redstone_wall_torch":
            pr["lit"] = "true" if p[0] == cb.lever_pos[0] - 2 else "false"

    # 启动器反相输入总线在静置时的固有通电状态（与下游 Q 输出隔离）
    lx, ry, oz = cb.lever_pos
    p15 = (lx - 2, ry, oz + 4)
    if p15 in out:
        pr = dict(out[p15][1]); pr["power"] = "15"; out[p15] = ("minecraft:redstone_wire", pr)
    for k in range(7):
        p = (lx - 2 + k, ry, oz + 5)
        if p in out and out[p][0] == "minecraft:redstone_wire":
            pr = dict(out[p][1]); pr["power"] = str(14 - k); out[p] = ("minecraft:redstone_wire", pr)
    p_rin1 = (lx + 5, ry, oz + 5)
    if p_rin1 in out:
        pr = dict(out[p_rin1][1]); pr["powered"] = "true"; out[p_rin1] = ("minecraft:repeater", pr)
    return out


def save_litematic_from_circuit(cb, out_path, name="music", author="MP3 NoteBox Generator"):
    """将离线电路状态导出为 Litematica .litematic，并返回元数据字典。"""
    from litemapy import Region, Schematic, BlockState

    states = compute_offline_states(cb)
    minx, miny, minz = cb.box[0], cb.box[1], cb.box[2]
    maxx, maxy, maxz = cb.box[3], cb.box[4], cb.box[5]
    w, h, l = maxx - minx + 1, maxy - miny + 1, maxz - minz + 1

    lever_local = (cb.lever_pos[0] - minx, cb.lever_pos[1] - miny, cb.lever_pos[2] - minz)
    desc = (f"音符盒演奏 | 拉杆相对包围盒最小角坐标({lever_local[0]},{lever_local[1]},{lever_local[2]}) "
            f"| 右键ON播放，播完后先OFF再ON重播")

    region = Region(0, 0, 0, w, h, l)
    blocks_list = []
    for (x, y, z), (bid, props) in states.items():
        lx, ly, lz = x - minx, y - miny, z - minz
        region[(lx, ly, lz)] = BlockState(bid, **{k: str(v) for k, v in props.items()})
        blocks_list.append((lx, ly, lz, bid, dict(props)))

    schem = Schematic(name=name, author=author, description=desc,
                      regions={"main": region}, lm_version=6, lm_subversion=1, mc_version=4189)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    schem.save(str(out_path), update_meta=True)

    from collections import Counter
    inst_counts = Counter(pr.get("instrument") for _, _, _, bid, pr in blocks_list if bid == "minecraft:note_block")
    return {
        "size": [w, h, l],
        "total_blocks": len(states),
        "note_blocks": len(cb.expected),
        "inst_counts": dict(inst_counts),
        "layers": len(cb.groups),
        "lever_local": list(lever_local),
        "expected": cb.expected,
        "lever_abs_internal": cb.lever_pos,
    }
