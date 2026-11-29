# Copyright 2026 Joshua Warren
# SPDX-License-Identifier: MIT

# Reassemble text produced by disasm.py back into encoded instruction
# words. The grammar is derived from AGX2.xml per encoding case; every
# synthesized candidate is passed back through the real decoder, so a
# grammar gap can only shrink coverage, never produce a wrong word.

import re
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))
from isa import isa


def insert_bits(bits, v):
    """Inverse of Bits.extract: place consecutive chunks of v at each
    range in spec order."""
    out = 0
    n = 0
    for r in bits.ranges:
        out |= ((v >> n) & r.size_mask) << r.start
        n += r.size
    return out
from test.disasm import map_value, map_mod, map_op, decode_float_immediate

REG_SUFFIXES = ('abs', 'neg', 'sx')
TOKEN_RE = re.compile(r'^(d?)([a-z])(\d+)([lh]?)$')


class Token:
    def __init__(self, pre, whole, part):
        self.pre = pre
        self.whole = whole
        self.part = part


def parse_operand_text(text):
    """Split rendered operand text into hint, tokens, suffixes, scalar."""
    out = {'hint': '', 'tokens': [], 'suffixes': set(), 'scalar': None}

    body = text
    if body and body[0] in '^$':
        out['hint'] = body[0]
        body = body[1:]

    while True:
        m = re.search(r'\.(' + '|'.join(REG_SUFFIXES) + ')$', body)
        if not m:
            break
        out['suffixes'].add(m.group(1))
        body = body[:m.start()]

    for piece in body.split('_'):
        m = TOKEN_RE.match(piece)
        if m is None:
            out['scalar'] = body
            out['tokens'] = []
            return out
        size_pre, pre, num, part = m.groups()
        out['tokens'].append(Token(size_pre + pre, int(num), part or None))

    return out


def encode_field(bits, value):
    return insert_bits(bits, value)


def decode_operand(v, kind_name, length):
    r = map_op(v, kind_name, 0, None, length)
    return '_' if r is None else str(r)


_op_cand_cache = {}
_none_cand_cache = {}


def operand_candidates(text, kind_name, length):
    """All encoded operand values that decode back to text."""
    key = (text, kind_name, length)
    if key in _op_cand_cache:
        return _op_cand_cache[key]

    cands = set()
    for case in isa.encodings[kind_name].cases:
        for v in synth_case(text, case, length):
            if decode_operand(v, kind_name, length) == text:
                cands.add(v)
    _op_cand_cache[key] = cands
    return cands


def none_candidates(kind_name, length):
    """All encoded operand values that decode to None (omitted or '_')."""
    key = (kind_name, length)
    if key in _none_cand_cache:
        return _none_cand_cache[key]

    cands = set()
    for case in isa.encodings[kind_name].cases:
        if case.kind is None:
            for v in enumerate_mods(case, 0, None):
                if map_op(v, kind_name, 0, None, length) is None:
                    cands.add(v)
    _none_cand_cache[key] = cands
    return cands


def synth_case(text, case, length):
    """Yield candidate encoded values for one encoding case."""
    parsed = parse_operand_text(text)

    if case.kind is None:
        if parsed['scalar'] != '_' or parsed['tokens']:
            return
        yield from enumerate_mods(case, 0, None)
        return

    kind_name = case.kind.name
    kind_shift = case.kind.shift

    signed = case.kind.kind == 'signed'
    eff_kind = 'signed' if signed else kind_name
    if eff_kind in ('cf', 'ts', 'ss', 'fimm', 'imm', 'signed'):
        for base in scalar_bases(parsed['scalar'], eff_kind, case.kind.bits.size()):
            if base is None or base < 0:
                continue
            if kind_shift and (base & ((1 << kind_shift) - 1)) != 0:
                continue
            if (base >> kind_shift) >= (1 << case.kind.bits.size()):
                continue
            bits = encode_field(case.kind.bits, base >> kind_shift)
            yield from enumerate_mods(case, bits, parsed)
        return

    if parsed['scalar'] is not None or not parsed['tokens']:
        return

    toks = parsed['tokens']
    size = reg_size(toks[0])
    want_pre = ('d' if size == 64 else '') + kind_name[0]
    for t in toks:
        if t.pre != want_pre or (t.part is None) != (size != 16):
            return

    regs = [(t.whole << 1) | (t.part == 'h') for t in toks]
    step = size // 16
    base = regs[0]
    if any(regs[i] - base != i * step for i in range(len(toks))):
        return

    if (base >> kind_shift) >= (1 << case.kind.bits.size()):
        return
    if kind_shift and (base & ((1 << kind_shift) - 1)) != 0:
        return

    desc = {
        'hint': parsed['hint'],
        'size': size,
        'count': len(toks),
        'suffixes': parsed['suffixes'],
    }
    bits = encode_field(case.kind.bits, base >> kind_shift)
    yield from enumerate_mods(case, bits, desc)


def reg_size(tok):
    if tok.part is None:
        return 64 if tok.pre.startswith('d') else 32
    return 16


def scalar_bases(scalar, kind_name, length):
    """Base values for scalar operand kinds, or [None]."""
    if scalar is None:
        return []

    m = re.match(r'^(cf|ts|ss)(\d+)$', scalar)
    if m:
        return [int(m.group(2))] if m.group(1) == kind_name else []

    if kind_name == 'fimm':
        try:
            want = float(scalar)
        except ValueError:
            return []
        return [n for n in range(256) if decode_float_immediate(n) == want]

    try:
        t = int(scalar)
    except ValueError:
        return []

    if kind_name == 'signed':
        return [t] if t >= 0 else [(1 << length) + t]
    return [t]


def check_props(case, desc):
    if desc is None or 'size' not in desc:
        return True

    props = case.properties

    if 'size64' in props and desc['size'] != 64:
        return False
    if 'size32' in props and not any(m.name == 'size32' for m in case.modifiers):
        if desc['size'] != 32:
            return False

    if 'count' in props:
        want = int(props['count'])
        if want == 0:
            if desc['count'] != 4:
                return False
        elif desc['count'] != want:
            return False

    return True


def mod_values(mod, desc):
    """Allowed modifier values given parsed text; None = inconsistent."""
    name = mod.name

    if desc is None:
        return range(1 << mod.bits.size())

    hint = desc['hint']
    sfx = desc['suffixes']

    if name == 'cache':
        return [1] if hint == '$' else ([] if hint == '^' else [0])
    if name == 'discard':
        return [1] if hint == '^' else ([] if hint == '$' else [0])
    if name == 'hint':
        return [3] if hint == '^' else ([2] if hint == '$' else [1])
    if name == 'size32':
        if desc['size'] == 64:
            return [0, 1]
        return [1] if desc['size'] == 32 else [0]
    if name == 'size64':
        return [1] if desc['size'] == 64 else [0]
    if name == 'count':
        out = [desc['count'] if desc['count'] < (1 << mod.bits.size()) else 0]
        if desc['count'] == 4:
            out = sorted(set(out + [0]))
        return out
    if name == 'mask':
        n = desc['count']
        return [v for v in range(1 << mod.bits.size()) if bin(v).count('1') == n]
    if name in ('abs', 'neg', 'sx'):
        return [1] if name in sfx else [0]
    if name == 'zx':
        return [0] if 'sx' in sfx else [1]

    return range(1 << mod.bits.size())


def enumerate_mods(case, base_val, desc):
    """Yield v = exact.value | base_val | modifier deposits."""
    if not check_props(case, desc):
        return

    specs = []
    for mod in case.modifiers:
        domain = mod_values(mod, desc)
        if domain is None or len(domain) == 0:
            return
        specs.append((mod, domain))

    def rec(i, acc):
        if i == len(specs):
            yield acc
            return
        mod, domain = specs[i]
        for val in domain:
            yield from rec(i + 1, acc | encode_field(mod.bits, val))

    yield from rec(0, case.exact.value | base_val)


def imm_candidates(text, imm):
    """All v with map_value(v, imm.kind, size) == text."""
    size = imm.bits.size()
    kind = imm.kind

    if kind in isa.enums:
        m = re.match(r'^unk(\d+)$', text)
        if m:
            v = int(m.group(1))
            return {v} if 0 <= v < (1 << size) and v not in isa.enums[kind].values else set()
        return {val for val in isa.enums[kind].values
                if str(map_value(val, kind, size)) == text}

    try:
        t = int(text)
    except ValueError:
        return set()

    if kind == 'signed':
        cands = {t} if t >= 0 else {(1 << size) + t}
        return {v for v in cands
                if 0 <= v < (1 << size) and str(map_value(v, kind, size)) == text}

    return {t} if 0 <= t < (1 << size) else set()


def imm_none_candidates(imm):
    """All v with map_value -> None (enum defaults), or empty."""
    if imm.kind not in isa.enums:
        return set()
    return {val for val, ev in isa.enums[imm.kind].values.items() if ev.display is None}


def mod_candidates(text, mod):
    """All v with map_mod(v, mod) printing == text."""
    size = mod.bits.size()
    return {v for v in range(1 << size) if str(map_mod(v, mod)) == text}


def mod_none_candidates(mod):
    return {v for v in range(1 << mod.bits.size()) if map_mod(v, mod) is None}
