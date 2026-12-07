# Copyright 2026 Joshua Warren
# SPDX-License-Identifier: MIT

# Round-trip harness: for every case in a cases.txt-style file,
# disassemble the bytes, reassemble the rendered text, and check whether
# the reassembled word is byte-identical to the input.
#
#   python3 test-roundtrip.py test/cases.txt
#
# Per case one of:
#   identical     reassembly set is exactly the input word
#   ambiguous     input is in the reassembly set but other words decode
#                 to the same text (the text is lossy for this encoding)
#   mismatch      reassembly produced words, none equal the input
#   unassembled   no instruction in the ISA can produce the text at this
#                 length, or a token produced no candidates at all

import sys
import os
import textwrap
import collections

sys.path.insert(0, os.path.dirname(__file__))
from isa import isa
from test.asm import insert_bits
from test.disasm import disasm
from test.asm import (operand_candidates, none_candidates, imm_candidates,
                      imm_none_candidates, mod_candidates, mod_none_candidates)

MAX_WORDS = 20000


def instr_candidates(mnemonic, length):
    return [i for i in isa.instrs.values()
            if i.display == mnemonic and length in i.length]


def field_domains(instr, tokens):
    """Yield (field-values) assignments for one instruction.

    Field order is print order: dests, sources, immediates, modifiers
    (minus 'length'). dests always consume a token ('_' if the operand
    decodes to None). sources/immediates/modifiers may consume a token or
    take a None-decoding value, which is omitted from the text.
    """
    fields = []

    for d in instr.dests:
        fields.append(('dest', d, operand_candidates, none_candidates))

    for s in instr.sources:
        fields.append(('src', s, operand_candidates, none_candidates))

    for i in instr.immediates:
        fields.append(('imm', i, imm_candidates, imm_none_candidates))

    for m in instr.modifiers:
        if m.name == 'length':
            continue
        fields.append(('mod', m, mod_candidates, mod_none_candidates))

    def none_args(opt, spec):
        return (spec.kind, spec.bits.size()) if opt == 'src' else (spec,)

    def cand_args(opt, spec, token):
        return (token, spec.kind, spec.bits.size()) if opt == 'src' else (token, spec)

    def rec(fi, ti, values):
        if fi == len(fields):
            if ti == len(tokens):
                yield values
            return

        opt, spec, cand_fn, none_fn = fields[fi]

        if opt == 'dest':
            if ti < len(tokens):
                for v in cand_fn(tokens[ti], spec.kind, spec.bits.size()):
                    yield from rec(fi + 1, ti + 1, values | {spec: v})
            return

        for v in none_fn(*none_args(opt, spec)):
            yield from rec(fi + 1, ti, values | {spec: v})
        if ti < len(tokens):
            for v in cand_fn(*cand_args(opt, spec, tokens[ti])):
                yield from rec(fi + 1, ti + 1, values | {spec: v})

    yield from rec(0, 0, {})


def reassemble(asm, length):
    """Set of instruction words the text can encode at this byte length."""
    parts = asm.strip().split(None, 1)
    mnemonic = parts[0]
    tokens = [] if len(parts) == 1 or not parts[1] else parts[1].split(', ')

    words = set()
    for instr in instr_candidates(mnemonic, length):
        for values in field_domains(instr, tokens):
            word = instr.exact.value
            for spec, v in values.items():
                word |= insert_bits(spec.bits, v)
            if instr.length_spec is not None:
                idx = instr.length.index(length)
                word |= insert_bits(instr.length_spec.bits, idx)

            # Overlapping operand fields admit words that decode as a
            # DIFFERENT instruction (e.g. 'load r0, du64, ...' assembling to
            # a word that decodes as 'load r0_r1, du64, ...'). A candidate
            # only counts when it decodes back to exactly this text at this
            # length; otherwise the set reports semantically different
            # encodings as reserved/don't-care alternatives.
            wlen, wtxt = disasm(word)
            if wtxt != asm or wlen != length:
                continue

            words.add(word)
            if len(words) > MAX_WORDS:
                return words
    return words


def main(path):
    counts = {'identical': 0, 'ambiguous': 0, 'mismatch': 0, 'unassembled': 0}
    details = {k: [] for k in counts}
    disasm_errors = 0

    for case in open(path).read().strip().split('\n'):
        first = case.split(' ')[0]
        ref = case[len(first):].strip()

        lst = [int(x, 16) for x in textwrap.wrap(first, 2)]
        padded = lst + [0xCA, 0xFE, 0xBA, 0xBE] * 16
        raw = sum([x << (8 * i) for i, x in enumerate(padded)])
        orig = sum([x << (8 * i) for i, x in enumerate(lst)])

        dlen, asm = disasm(raw)
        if asm != ref or dlen != len(lst):
            disasm_errors += 1
            print(f'DISASM-ERR {first} {asm!r} != {ref!r}')
            continue

        words = reassemble(asm, len(lst))
        if not words:
            counts['unassembled'] += 1
            details['unassembled'].append(case)
        elif orig in words and len(words) == 1:
            counts['identical'] += 1
        elif orig in words:
            diff = frozenset(b for w in words for b in range(len(lst) * 8)
                             if (w ^ orig) & (1 << b))
            counts['ambiguous'] += 1
            details['ambiguous'].append((case, sorted(diff), len(words)))
        else:
            counts['mismatch'] += 1
            details['mismatch'].append(case)

    total = sum(counts.values())
    print(f'\n{total} cases: {counts["identical"]} identical, '
          f'{counts["ambiguous"]} ambiguous, {counts["mismatch"]} mismatch, '
          f'{counts["unassembled"]} unassembled, {disasm_errors} disasm errors')

    if details['ambiguous']:
        groups = collections.Counter(tuple(d[1]) for d in details['ambiguous'])
        print('\n== ambiguous (bit positions the printed form leaves free) ==')
        for diff, n in groups.most_common():
            ex = next(c for c, dd, nw in details['ambiguous'] if tuple(dd) == diff)
            nw = next(nw for c, dd, nw in details['ambiguous'] if tuple(dd) == diff)
            print(f'  {n:>3}x bits {diff}  e.g. {ex}  ({nw} words)')

    for kind in ('mismatch', 'unassembled'):
        if details[kind]:
            print(f'\n== {kind} ==')
            for c in details[kind]:
                print(' ', c)

    sys.exit(1 if (counts['mismatch'] or counts['unassembled'] or disasm_errors) else 0)


if __name__ == '__main__':
    main(sys.argv[1])
