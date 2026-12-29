# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fingerprint a stock round-trip, including non-RNA fields and raw array payloads."""
import hashlib
import math
import re
import struct
from collections import ChainMap
from functools import lru_cache

WORD = struct.Struct('<Q')


# Only geometry of the live editor layout varies with window decoration.
WINDOW_GEOMETRY = {
    'ScrVert': {'vec'},
    'ScrArea': {'totrct', 'winx', 'winy'},
    'ScrGlobalAreaData': {'cur_fixed_height', 'size_min', 'size_max'},
    'ARegion': {'winrct', 'winx', 'winy', 'sizex', 'sizey'},
    'View2D': {'tot', 'cur', 'vert', 'hor', 'mask', 'winx', 'winy', 'oldwinx', 'oldwiny'},
}


def layout(dna, windowed=False, members=None):
    """Decode embedded SDNA into pointer offsets and volatile byte ranges."""
    cursor = 0

    def marker(key):
        nonlocal cursor
        cursor = (cursor + 3) & ~3
        if dna[cursor:cursor+4] != key:
            raise ValueError(f"missing DNA marker {key}")
        cursor += 4

    def numbers(count=1, code='I'):
        nonlocal cursor
        fmt = struct.Struct(f'<{count}{code}')
        result = fmt.unpack_from(dna, cursor)
        cursor += fmt.size
        return result

    def strings():
        nonlocal cursor
        result = []
        for _ in range(numbers()[0]):
            end = dna.index(0, cursor)
            result.append(dna[cursor:end].decode())
            cursor = end + 1
        return result

    marker(b'SDNA')
    marker(b'NAME')
    names = strings()
    marker(b'TYPE')
    types = strings()
    marker(b'TLEN')
    sizes = numbers(len(types), 'H')
    marker(b'STRC')
    fields = {}
    for _ in range(numbers()[0]):
        typ, count = numbers(2, 'H')
        fields[typ] = [numbers(2, 'H') for _ in range(count)]

    @lru_cache(None)
    def offsets(typ):
        pos, pointers, ignored = 0, [], []
        for subtype, key in fields[typ]:
            name = names[key]
            dimensions = tuple(map(int, re.findall(r'\[(\d+)\]', name)))
            count = math.prod(dimensions)
            pointer = name.startswith(('*', '(*'))
            stride = 8 if pointer else sizes[subtype]
            owner = types[typ]
            field = name.split('[', 1)[0]
            if members is not None:
                members.setdefault(owner, []).append(
                    (pos, pos + count * stride, field, dimensions, stride, types[subtype], pointer))
            if (name.startswith('_pad') or (owner, name) in {('ID', 'session_uid'),
                                                           ('Mesh', 'face_sets_color_seed'),
                                                           ('SpaceButs', 'dataicon'),
                                                           ('ARegion', 'overlap')}
                    or (windowed and field in WINDOW_GEOMETRY.get(owner, ()))):
                ignored.append((pos, count * stride))
            elif pointer:
                pointers.extend(pos + i * stride for i in range(count))
            elif subtype in fields:
                sub_ptrs, sub_ignored = offsets(subtype)
                for i in range(count):
                    start = pos + i * stride
                    pointers.extend(start + off for off in sub_ptrs)
                    ignored.extend((start + off, n) for off, n in sub_ignored)
            pos += count * stride
        if pos != sizes[typ]:
            raise ValueError(f'unsupported layout for {types[typ]} ({pos} != {sizes[typ]})')
        return pointers, ignored

    return [(types[t], sizes[t], *offsets(t)) for t in fields]


def normalize(data, addresses, schema, count):
    if not schema:
        # Untyped DATA includes both packed bytes and arrays of ID pointers.
        for pos in range(0, len(data) - 7, 8):
            value, = WORD.unpack_from(data, pos)
            if value in addresses:
                WORD.pack_into(data, pos, addresses[value])
        return
    name, size, pointers, ignored = schema
    if size * count > len(data):
        raise ValueError(f'truncated {name} array')
    for start in range(0, size * count, size):
        for off in pointers:
            pos = start + off
            value, = WORD.unpack_from(data, pos)
            if value:
                # Runtime pointers without a saved target have only presence.
                WORD.pack_into(data, pos, addresses.get(value, 1))
        for off, n in ignored:
            data[start + off:start + off + n] = bytes(n)


class Blocks:
    def __init__(self, stream, windowed):
        from _blendfile_header import BlendFileHeader, BlockHeader
        self.stream = stream
        self.blocks = []
        self.members = {}
        header = BlendFileHeader(stream)
        if header.pointer_size != 8 or not header.is_little_endian:
            raise ValueError('requires a little-endian 64-bit file')
        reader = header.create_block_header_struct()
        self.schema = None
        while True:
            block = BlockHeader(stream, reader)
            if block.code == b'ENDB':
                break
            if block.code == b'DNA1':
                self.schema = layout(stream.read(block.size), windowed, self.members)
                continue
            self.blocks.append((block, stream.tell()))
            stream.seek(block.size, 1)
        if not self.schema:
            raise ValueError('missing DNA')
        self.addresses = {b.addr_old: i for i, (b, _) in enumerate(self.blocks, 2) if b.addr_old}

        # Blender clears its DATA map after direct-linking each ID. In particular,
        # temporary AttributeArray descriptors can reuse addresses in the next
        # mesh. Only owners shadowed by a later DATA block need an override.
        self.local = {}
        start = 0
        overrides = {}
        for i in range(len(self.blocks) + 1):
            if i == len(self.blocks) or self.blocks[i][0].code != b'DATA':
                if overrides:
                    scoped = ChainMap(overrides, self.addresses)
                    self.local.update(dict.fromkeys(range(start, i), scoped))
                start, overrides = i, {}
            else:
                address = self.blocks[i][0].addr_old
                if address in overrides:
                    raise ValueError(f'duplicate DATA address in owner block {start} at block {i}')
                if address and self.addresses[address] != i + 2:
                    overrides[address] = i + 2

    def info(self, index):
        block, _ = self.blocks[index]
        return self.schema[block.sdna_index] if block.sdna_index else None

    def payload(self, index):
        block, offset = self.blocks[index]
        self.stream.seek(offset)
        data = bytearray(self.stream.read(block.size))
        if len(data) != block.size:
            raise ValueError(f'truncated block {index}')
        normalize(data, self.local.get(index, self.addresses), self.info(index), block.count)
        return data

    def signature(self, index):
        if index >= len(self.blocks):
            return None
        block, _ = self.blocks[index]
        info = self.info(index)
        return [block.code.decode(), info[0] if info else '', block.count, block.size]

    def owner(self, index):
        # ID.name includes the two-byte type prefix. DATA belongs to the preceding ID.
        while index >= 0 and self.blocks[index][0].code == b'DATA':
            index -= 1
        if index < 0 or not self.info(index):
            return ''
        name = self.info(index)[0]
        if name != 'ID' and not any(m[0] == 0 and m[5] == 'ID' and not m[6]
                                    for m in self.members.get(name, ())):
            return ''
        for start, end, field, *_ in self.members['ID']:
            if field == 'name':
                self.stream.seek(self.blocks[index][1] + start)
                return self.stream.read(end - start).split(b'\0', 1)[0].decode('utf8', 'replace')
        return ''


def fingerprint(path, windowed=False):
    with path.open('rb') as stream:
        file = Blocks(stream, windowed)
        return [file.signature(i) + [hashlib.sha256(file.payload(i)).hexdigest()]
                for i in range(len(file.blocks))]


def field_at(members, schema, offset):
    """Resolve the differing byte to a scalar, including nested structures and array indices."""
    if schema:
        name, size = schema[:2]
        element, relative = divmod(offset, size)
        path = f'{name}[{element}]'
        while name in members:
            member = next((m for m in members[name] if m[0] <= relative < m[1]), None)
            if member is None:
                break
            start, _, field, dims, stride, name, pointer = member
            index, relative = divmod(relative - start, stride)
            path += '.' + field
            for i in range(len(dims)):
                component, index = divmod(index, math.prod(dims[i+1:]))
                path += f'[{component}]'
            if pointer or name not in members:
                return path, offset - relative, stride, 'pointer' if pointer else name
    pos = offset // 4 * 4
    return f'raw@{pos}', pos, 4, 'raw'


def value(data, pos, size, kind):
    chunk = data[pos:pos + size]
    if kind == 'raw':
        # Untyped DATA can hold coordinates or arbitrary bytes. Display both interpretations.
        return chunk.hex() + (f' (float {struct.unpack("<f", chunk)[0]!r})' if len(chunk) == 4 else '')
    if kind in ('float', 'double') and size in (4, 8):
        number, = struct.unpack('<f' if size == 4 else '<d', chunk)
        return f'{number!r} ({chunk.hex()})'
    return str(int.from_bytes(chunk, 'little', signed=kind not in ('pointer', 'uchar', 'ushort',
                                                                  'uint', 'uint64_t')))


def raw_source(file, index):
    # Attribute payloads follow typed arrays such as CustomDataLayer. Match
    # their serialized pointer, without guessing the type of arbitrary bytes.
    address = file.blocks[index][0].addr_old
    if not address:
        return ''
    for previous in range(index - 1, -1, -1):
        block, start = file.blocks[previous]
        schema = file.info(previous)
        if schema and schema[2]:
            file.stream.seek(start)
            data = file.stream.read(block.size)
            for pos in range(0, schema[1] * block.count, schema[1]):
                for offset in schema[2]:
                    if WORD.unpack_from(data, pos + offset)[0] == address:
                        path, *_ = field_at(file.members, schema, pos + offset)
                        return path + ' '
        if block.code != b'DATA':
            break
    return ''


def explain(stock_path, candidate_path, index, windowed=False):
    """Read the first mismatching block with each file's own pointer map."""
    with stock_path.open('rb') as left, candidate_path.open('rb') as right:
        stock, candidate = Blocks(left, windowed), Blocks(right, windowed)
        a, b = stock.signature(index), candidate.signature(index)
        label = f'block {index} {stock.owner(index) if a else candidate.owner(index)}'
        if a != b:
            if a is None or b is None:
                return f'{label} header stock={a!r} candidate={b!r}'
            field = next(i for i in range(4) if a[i] != b[i])
            key = ('code', 'struct', 'count', 'size')[field]
            return f'{label} {a[1] or a[0]} header.{key} stock={a[field]!r} candidate={b[field]!r}'
        x, y = stock.payload(index), candidate.payload(index)
        offset = next(i for i, (u, v) in enumerate(zip(x, y)) if u != v)
        path, pos, size, kind = field_at(stock.members, stock.info(index), offset)
        if not stock.info(index):
            path = raw_source(stock, index) + path
        return (f'{label} {path} ({kind}) stock={value(x, pos, size, kind)} '
                f'candidate={value(y, pos, size, kind)}')
