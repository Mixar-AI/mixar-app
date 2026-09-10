# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixed total terrain work distributed over 1..64 native workers in ONE process."""
import textwrap


def fixture(units):
    return f'''import bpy
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj,do_unlink=True)
for index in range({units}):
    mesh=bpy.data.meshes.new('TileMesh'+str(index))
    obj=bpy.data.objects.new('Tile'+str(index),mesh)
    bpy.context.scene.collection.objects.link(obj)
'''


def programs(workers, units=64, grid=24):
    if not 1 <= workers <= units <= 64:
        raise ValueError('Require 1 <= workers <= fixed units <= 64')
    unit = f'''
import bpy
from math import sin,cos
n={grid}
vertices=[]
faces=[]
for y in range(n+1):
    for x in range(n+1):
        height=0.0
        for octave in range(6):
            frequency=2**octave
            height+=sin((x/n+index/8)*frequency)*cos(y/n*frequency)/frequency
        vertices.append((x/n,y/n,height))
for y in range(n):
    for x in range(n):
        a=y*(n+1)+x
        faces.append((a,a+1,a+n+2,a+n+1))
mesh=obj.data
mesh.from_pydata(vertices,[],faces)
obj.location=(index%8*2,index//8*2,0)
return index
'''
    function = 'def build_tile(index,obj):\n' + textwrap.indent(unit.strip(), '    ') + '\n'
    records=[]
    for worker in range(workers):
        indices=list(range(worker,units,workers))
        pairs=','.join(f'({i},tile{i})' for i in indices)
        records.append({'filename':f'fixed-work-{worker}.py',
            'objects':{f'tile{i}':f'Tile{i}' for i in indices},
            'source':function+f'__result__=[build_tile(index,obj) for index,obj in [{pairs}]]'})
    return records


def oracle(scene, destination, units, grid):
    return f'''
import bpy,json,hashlib,struct,math
bpy.ops.wm.open_mainfile(filepath={str(scene)!r},use_scripts=False)
assert set(o.name for o in bpy.context.scene.objects)=={{'Tile'+str(i) for i in range({units})}}
snapshot={{}}
for i in range({units}):
    obj=bpy.data.objects['Tile'+str(i)]
    mesh=obj.data
    assert len(mesh.vertices)==({grid}+1)**2
    assert len(mesh.polygons)=={grid}**2
    assert len(mesh.edges)==2*{grid}*({grid}+1)
    assert tuple(obj.location)==(i%8*2,i//8*2,0)
    # Analytic spot checks accompany a full geometry hash and serial parity.
    for y,x in ((0,0),({grid}//2,{grid}//2),({grid},{grid})):
        vertex=mesh.vertices[y*({grid}+1)+x].co
        height=sum(math.sin((x/{grid}+i/8)*(2**o))*math.cos(y/{grid}*(2**o))/(2**o) for o in range(6))
        assert abs(vertex.z-height)<1e-6
    digest=hashlib.sha256()
    for vertex in mesh.vertices:
        assert all(math.isfinite(v) for v in vertex.co)
        digest.update(struct.pack('<fff',*vertex.co))
    for face in mesh.polygons:
        assert len(face.vertices)==4
        digest.update(struct.pack('<IIII',*face.vertices))
    snapshot[obj.name]=digest.hexdigest()
with open({str(destination)!r},'w') as stream:json.dump(snapshot,stream,sort_keys=True)
'''
