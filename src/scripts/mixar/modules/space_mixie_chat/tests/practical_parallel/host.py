# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-thread baseline, fixture creation, and independent reopen verification."""
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
import time
import bpy


def write(path,value):
    Path(path).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n')


def clean():
    for obj in list(bpy.data.objects): bpy.data.objects.remove(obj,do_unlink=True)


def fixture(config):
    clean()
    if config['case']=='shared_mesh':
        n=config['parameters']['grid']
        mesh=bpy.data.meshes.new('SharedMesh')
        mesh.from_pydata([(x/n*4,y/n*4,0) for y in range(n+1) for x in range(n+1)],[],
                        [(y*(n+1)+x,y*(n+1)+x+1,(y+1)*(n+1)+x+1,(y+1)*(n+1)+x)
                         for y in range(n) for x in range(n)])
        for name,x in [('BenchShared',0),('BenchLinked',6)]:
            obj=bpy.data.objects.new(name,mesh);bpy.context.scene.collection.objects.link(obj);obj.location.x=x
    bpy.ops.wm.save_as_mainfile(filepath=config['fixture'])


def sequential(config):
    bpy.ops.wm.open_mainfile(filepath=config['fixture'],use_scripts=False)
    records=json.loads(Path(config['manifest']).read_text())['scripts']
    # Compile before timing; parallel source admission also compiles before workers start.
    prepared=[compile(r['source'],r['filename'],'exec') for r in records]
    tasks=[];started=time.perf_counter()
    for index,(record,code) in enumerate(zip(records,prepared)):
        scope={'__builtins__':__builtins__}
        scope.update({alias:bpy.data.objects[name] for alias,name in record.get('objects',{}).items()})
        try:
            exec(code,scope,scope)
            tasks.append(dict(task_index=index,status='success',error=None))
        except Exception as exc:
            tasks.append(dict(task_index=index,status='error',error=f'{type(exc).__name__}: {exc}'))
    seconds=time.perf_counter()-started
    bpy.context.view_layer.update()
    bpy.ops.wm.save_as_mainfile(filepath=config['scene'])
    write(config['receipt'],dict(worker_wall_seconds=seconds,tasks=tasks,
        version=bpy.app.version_string,gil_enabled=getattr(sys,'_is_gil_enabled',lambda:None)()))
    if any(r['status']!='success' for r in tasks): raise RuntimeError('Sequential workload failed')


def geometry(mesh):
    digest=hashlib.sha256()
    for vertex in mesh.vertices:
        for v in vertex.co:
            if not math.isfinite(v): raise AssertionError('Non-finite geometry')
            digest.update(struct.pack('<q',round(v*100000)))
    for polygon in mesh.polygons:
        digest.update(struct.pack('<I',len(polygon.vertices)))
        for i in polygon.vertices: digest.update(struct.pack('<I',i))
    for edge in sorted(tuple(sorted(e.vertices)) for e in mesh.edges):
        digest.update(struct.pack('<II',*edge))
    return dict(vertices=len(mesh.vertices),edges=len(mesh.edges),faces=len(mesh.polygons),sha256_1e5=digest.hexdigest())


def material(mat):
    result={'name':mat.name,'nodes':[],'links':[]}
    if not mat.use_nodes: return result
    tree=mat.node_tree
    for node in sorted(tree.nodes,key=lambda x:x.name):
        values=[]
        for side in ('inputs','outputs'):
            for i,socket in enumerate(getattr(node,side)):
                if not hasattr(socket,'default_value'): continue
                v=socket.default_value
                if socket.type in ('VALUE','INT','BOOLEAN'): v=round(float(v),5)
                elif socket.type in ('RGBA','VECTOR'): v=[round(float(x),5) for x in v]
                else: continue
                values.append([side,i,v])
        result['nodes'].append([node.name,node.bl_idname,values])
    result['links']=sorted([e.from_node.name,e.from_socket.identifier,e.to_node.name,e.to_socket.identifier]
                           for e in tree.links)
    return result


def verify(config):
    bpy.ops.wm.open_mainfile(filepath=config['scene'],use_scripts=False)
    case,p,jobs=config['case'],config['parameters'],config['jobs']
    objects={o.name:o for o in bpy.context.scene.objects}
    expected=({'BenchShared','BenchLinked'} if case=='shared_mesh' else
              {f'Bench_{i}_{j}' for i in range(jobs) for j in range(p['cards'])} if case=='materials' else
              {f'Bench_{i}' for i in range(jobs)})
    assert set(objects)==expected, ('Unexpected or missing objects',sorted(objects),sorted(expected))
    snapshot={}
    for name,obj in sorted(objects.items()):
        assert obj.type=='MESH'
        data=geometry(obj.data)
        if case in ('terrain','shared_mesh'): counts=((p['grid']+1)**2,p['grid']**2)
        elif case=='products': counts=((p['rings']+1)*p['segments'],p['rings']*p['segments']+2)
        elif case=='city': counts=(p['buildings']*8,p['buildings']*6)
        else: counts=(4,1)
        assert (data['vertices'],data['faces'])==counts,(name,data,counts)
        expected_edges=(2*p['grid']*(p['grid']+1) if case in ('terrain','shared_mesh') else
                        (2*p['rings']+1)*p['segments'] if case=='products' else
                        p['buildings']*12 if case=='city' else 4)
        assert data['edges']==expected_edges
        if case=='shared_mesh': expected_location=(0 if name=='BenchShared' else 6,0,0)
        elif case=='materials':
            i,j=map(int,name.split('_')[1:]);expected_location=((i%5)*6+(j%3)*1.3,(i//5)*6+(j//3)*1.3,0)
        else:
            i=int(name.split('_')[1]);expected_location=((i%5)*6,(i//5)*6,0)
        assert all(abs(a-b)<1e-5 for a,b in zip(obj.location,expected_location))
        assert tuple(obj.scale)==(1,1,1) and tuple(obj.rotation_euler)==(0,0,0)
        if case=='shared_mesh':
            assert all(abs(v.co.z-jobs*0.125)<1e-6 for v in obj.data.vertices)
        if case=='materials':
            assert len(obj.data.materials)==1
            tree=obj.data.materials[0].node_tree
            assert len(tree.nodes)==5 and len(tree.links)==4
            i,j=map(int,name.split('_')[1:])
            assert abs(tree.nodes['Noise'].inputs['Scale'].default_value-(3+j/4))<1e-6
            assert abs(tree.nodes['Surface'].inputs['Metallic'].default_value-(i%2)*0.75)<1e-6
        snapshot[name]=dict(geometry=data,location=[round(x,5) for x in obj.location],
            scale=[round(x,5) for x in obj.scale],rotation=[round(x,5) for x in obj.rotation_euler],
            materials=[material(m) for m in obj.data.materials])
    if case=='shared_mesh': assert objects['BenchShared'].data is objects['BenchLinked'].data
    write(config['verification'],dict(ok=True,version=bpy.app.version_string,objects=snapshot))
    if config.get('render'): render(config)


def render(config):
    from mathutils import Vector
    scene=bpy.context.scene
    corners=[o.matrix_world@Vector(v) for o in scene.objects for v in o.bound_box]
    lo=Vector(tuple(min(v[i] for v in corners) for i in range(3)))
    hi=Vector(tuple(max(v[i] for v in corners) for i in range(3)))
    center=(lo+hi)/2;span=max(hi-lo)
    camera=bpy.data.objects.new('ReviewCamera',bpy.data.cameras.new('ReviewCamera'))
    scene.collection.objects.link(camera);camera.location=center+Vector((0,-span,span*1.5+5))
    camera.rotation_euler=(center-camera.location).to_track_quat('-Z','Y').to_euler()
    camera.data.type='ORTHO';camera.data.ortho_scale=max(8,span*1.5);scene.camera=camera
    light=bpy.data.objects.new('ReviewSun',bpy.data.lights.new('ReviewSun','SUN'))
    scene.collection.objects.link(light);light.data.energy=3;light.rotation_euler=(0.4,-0.4,0)
    scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=8
    scene.cycles.use_denoising=False;scene.cycles.seed=0
    scene.render.resolution_x=800;scene.render.resolution_y=480;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG';scene.render.filepath=config['render']
    bpy.ops.render.render(write_still=True)


if __name__=='__main__':
    action,path=sys.argv[sys.argv.index('--')+1:]
    config=json.loads(Path(path).read_text())
    {'fixture':fixture,'sequential':sequential,'verify':verify}[action](config)
