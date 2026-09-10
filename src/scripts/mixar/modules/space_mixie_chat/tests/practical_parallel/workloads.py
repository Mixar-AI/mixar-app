# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixed useful work; no sleeps, clock budgets, or synthetic checksum loops."""
import textwrap

CASES = ('terrain', 'products', 'city', 'materials', 'shared_mesh')
PROFILES = {
    'smoke': dict(grid=12, rings=12, segments=24, buildings=4, cards=2),
    'standard': dict(grid=128, rings=160, segments=256, buildings=144, cards=8),
    'heavy': dict(grid=256, rings=256, segments=384, buildings=400, cards=12),
}

CREATE = '''
mesh=bpy.data.meshes.new(name+'Mesh')
mesh.from_pydata(vertices,[],faces)
obj=bpy.data.objects.new(name,mesh)
bpy.context.scene.collection.objects.link(obj)
obj.location=origin
'''

TERRAIN = '''
vertices=[]
faces=[]
for y in range(n+1):
    for x in range(n+1):
        px=x/n*4-2
        py=y/n*4-2
        height=0
        for octave in range(6):
            frequency=2**octave
            height+=sin((px+index*0.37)*frequency)*cos((py-index*0.19)*frequency)/frequency
        vertices.append((px,py,height*0.3))
for y in range(n):
    for x in range(n):
        a=y*(n+1)+x
        faces.append((a,a+1,a+n+2,a+n+1))
'''

PRODUCTS = '''
vertices=[]
faces=[]
for ring in range(rings+1):
    t=ring/rings
    radius=0.8+0.3*sin(t*pi*2)+0.08*cos(t*pi*6+index/8)
    for segment in range(segments):
        angle=segment/segments*pi*2
        flute=0.035*cos(angle*24)*(sin(t*pi)**2)
        vertices.append(((radius+flute)*cos(angle),(radius+flute)*sin(angle),t*4))
for ring in range(rings):
    for segment in range(segments):
        a=ring*segments+segment
        b=ring*segments+(segment+1)%segments
        faces.append((a,b,b+segments,a+segments))
faces.append(tuple(range(segments-1,-1,-1)))
faces.append(tuple(rings*segments+i for i in range(segments)))
'''

CITY = '''
vertices=[]
faces=[]
width=ceil(sqrt(buildings))
for building in range(buildings):
    x=(building%width)/width*4-2
    y=(building//width)/width*4-2
    side=1.4/width
    height=0.3+((building*17+index*13)%29)/18
    base=len(vertices)
    for z in (0,height):
        vertices.extend([(x-side,y-side,z),(x+side,y-side,z),(x+side,y+side,z),(x-side,y+side,z)])
    for face in ((0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)):
        faces.append(tuple(base+i for i in face))
'''

MATERIALS = '''
for card in range(cards):
    name='Bench_'+str(index)+'_'+str(card)
    vertices=[(-0.5,-0.5,0),(0.5,-0.5,0),(0.5,0.5,0),(-0.5,0.5,0)]
    faces=[(0,1,2,3)]
    origin=((index%5)*6+(card%3)*1.3,(index//5)*6+(card//3)*1.3,0)
    CREATE
    mat=bpy.data.materials.new(name+'Material')
    mat.use_nodes=True
    obj.data.materials.append(mat)
    nodes=mat.node_tree.nodes
    nodes.clear()
    for kind,label in (('ShaderNodeTexCoord','Coordinates'),('ShaderNodeMapping','Mapping'),('ShaderNodeTexNoise','Noise'),('ShaderNodeBsdfPrincipled','Surface'),('ShaderNodeOutputMaterial','Output')):
        nodes.new(kind).name=label
    nodes['Mapping'].inputs['Scale'].default_value=(2+card/8,2,1)
    nodes['Mapping'].inputs['Location'].default_value=(index/8,card/8,0)
    nodes['Noise'].inputs['Scale'].default_value=3+card/4
    nodes['Surface'].inputs['Roughness'].default_value=0.125+(card%6)/8
    nodes['Surface'].inputs['Metallic'].default_value=(index%2)*0.75
    links=mat.node_tree.links
    links.new(nodes['Coordinates'].outputs['Generated'],nodes['Mapping'].inputs['Vector'])
    links.new(nodes['Mapping'].outputs['Vector'],nodes['Noise'].inputs['Vector'])
    links.new(nodes['Noise'].outputs['Color'],nodes['Surface'].inputs['Base Color'])
    links.new(nodes['Surface'].outputs[0],nodes['Output'].inputs['Surface'])
'''.replace('    CREATE', textwrap.indent(CREATE.strip(), '    '))


def source(case, index, profile):
    p=PROFILES[profile]
    header=f'''import bpy
from math import sin,cos,pi,ceil,sqrt
index={index}
n={p['grid']}
rings={p['rings']}
segments={p['segments']}
buildings={p['buildings']}
cards={p['cards']}
name='Bench_'+str(index)
origin=((index%5)*6,(index//5)*6,0)
'''
    if case=='shared_mesh':
        return "from mathutils import Matrix\ntarget.data.transform(Matrix.Translation((0,0,0.125)))\n__result__=True\n"
    if case=='materials':
        body=MATERIALS
    else:
        body={'terrain':TERRAIN,'products':PRODUCTS,'city':CITY}[case]+CREATE
    return header+body+'\n__result__=True\n'


def scripts(case, jobs, profile):
    return [dict(source=source(case,i,profile),filename=f'{case}-{i}.py',
                 **({'objects':{'target':'BenchShared'}} if case=='shared_mesh' else {}))
            for i in range(jobs)]
