"""Original bounded grid/refine pairing on GEOS, with rigid child transforms.

The native engine receives a conservative convex hull, since the pinned jagua
importer does not support disconnected multipolygons. Certification is always
performed on unpacked original pieces by the unchanged checker.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import math,time
import numpy as np
from shapely.affinity import translate
from shapely.geometry import Polygon,GeometryCollection
import sblocks as b

PAIR_GAP=1.025
DENSITY_MIN=.85
GAIN_MIN=.02


def mrr_angle(poly):
    vertices=np.asarray(poly.minimum_rotated_rectangle.exterior.coords)[:-1]
    edges=np.roll(vertices,-1,axis=0)-vertices
    lengths=np.linalg.norm(edges,axis=1);maximum=float(lengths.max())
    angles=[math.degrees(math.atan2(e[1],e[0]))%180 for e,n in zip(edges,lengths) if n>=maximum*(1-1e-10)]
    return -min(angles)


def single_proxy(piece,index):
    raw=np.asarray(b.core.shape_polygon(piece),float)
    angle=0. if 'radius' in piece else mrr_angle(Polygon(raw))
    moved=b.core.transform(raw,angle,[0,0]);lo=moved.min(axis=0)
    return (moved-lo).tolist(),[dict(original_type=index,rotation=angle,translation=(-lo).tolist())]


def _piece_cache(piece):
    raw=np.asarray(b.core.shape_polygon(piece),float);poly=Polygon(raw)
    angles=[0.] if 'radius' in piece else list(dict.fromkeys(round(a%360,9) for a in [0.,180.,mrr_angle(poly)]))
    poses=[]
    for angle in angles:
        v=b.core.transform(raw,angle,[0,0]);geo=Polygon(v);center=np.array([geo.centroid.x,geo.centroid.y])
        v-=center
        poses.append(dict(rotation=angle,translation=-center,vertices=v,geom=Polygon(v),radius=float(np.linalg.norm(v,axis=1).max())))
    return dict(poses=poses,area=math.pi*piece['radius']**2 if 'radius' in piece else poly.area,
                box_area=poly.minimum_rotated_rectangle.area)


def _serialize_pair(best,i,j,total_area,box_area):
    if best is None:return None
    hull=best['hull'];angle=mrr_angle(hull)
    vertices=np.asarray(hull.exterior.coords)[:-1];vertices=b.core.transform(vertices,angle,[0,0]);lo=vertices.min(axis=0)
    vertices-=lo
    if not Polygon(vertices).exterior.is_ccw:vertices=vertices[::-1]
    children=[]
    for original_type,pose,shift in [(i,best['a'],np.zeros(2)),(j,best['b'],best['shift'])]:
        offset=b.core.transform([pose['translation']+shift],angle,[0,0])[0]-lo
        children.append(dict(original_type=original_type,rotation=float((pose['rotation']+angle)%360),translation=offset.tolist()))
    return dict(types=[i,j],vertices=vertices.tolist(),children=children,
        density=total_area/hull.area,gain=1-hull.area/box_area,internal_gap=best['gap'])


def find_pair(pieces,i,j,deadline,cache=None):
    cache=cache if cache is not None else [_piece_cache(p) for p in pieces]
    first,second=cache[i],cache[j];best=None
    def consider(pa,pb,shift):
        nonlocal best
        moved=translate(pb['geom'],xoff=float(shift[0]),yoff=float(shift[1]))
        gap=pa['geom'].distance(moved)
        if gap<PAIR_GAP:return
        hull=GeometryCollection([pa['geom'],moved]).convex_hull
        if best is None or hull.area<best['hull'].area:
            best=dict(a=pa,b=pb,shift=np.asarray(shift,float),hull=hull,gap=gap)
    directions=[0,180,90,270,45,225,135,315]
    for pa in first['poses']:
        for pb in second['poses']:
            if time.perf_counter()>=deadline:break
            if pa['geom'].distance(pb['geom'])>=PAIR_GAP:
                consider(pa,pb,np.zeros(2));continue
            far=pa['radius']+pb['radius']+PAIR_GAP+.001
            for degrees in directions:
                if time.perf_counter()>=deadline:break
                radians=math.radians(degrees);direction=np.array([math.cos(radians),math.sin(radians)])
                low,high=0.,far
                for _ in range(min(22,max(10,math.ceil(math.log2(far/.005))))):
                    if time.perf_counter()>=deadline:break
                    middle=(low+high)/2;offset=middle*direction
                    distance=pa['geom'].distance(translate(pb['geom'],xoff=float(offset[0]),yoff=float(offset[1])))
                    if distance>=PAIR_GAP:high=middle
                    else:low=middle
                consider(pa,pb,high*direction)
    if best:
        # Cartesian refinement stays feasible; no collision tolerance is relaxed.
        bounds=best['a']['geom'].bounds+best['b']['geom'].bounds
        sizes=[bounds[2]-bounds[0],bounds[3]-bounds[1],bounds[6]-bounds[4],bounds[7]-bounds[5]]
        step=max(.05,min(sizes)*.04)
        for scale in [step,step/2,step/4]:
            for dx,dy in [(scale,0),(-scale,0),(0,scale),(0,-scale),(scale,scale),(-scale,-scale)]:
                if time.perf_counter()>=deadline:break
                consider(best['a'],best['b'],best['shift']+np.array([dx,dy]))
    return _serialize_pair(best,i,j,first['area']+second['area'],first['box_area']+second['box_area'])


def assemble(data,candidates,min_density=DENSITY_MIN,min_gain=GAIN_MIN):
    remaining=[p['quantity'] for p in data['pieces']];proxies=[];children=[];paired_count=0;selected=[]
    for candidate in sorted(candidates,key=lambda c:(-c['gain'],-c['density'],c['types'])):
        if candidate['density']<min_density or candidate['gain']<min_gain or candidate['internal_gap']<1.02:continue
        i,j=candidate['types']
        quantity=remaining[i]//2 if i==j else min(remaining[i],remaining[j])
        if not quantity:continue
        proxies.append(dict(id=f'proxy{len(proxies)}',quantity=quantity,vertices=candidate['vertices']))
        children.append(candidate['children']);remaining[i]-=quantity;remaining[j]-=quantity
        paired_count+=2*quantity;selected.append(dict(types=[i,j],quantity=quantity,density=candidate['density'],
            gain=candidate['gain'],internal_gap=candidate['internal_gap']))
    for i,quantity in enumerate(remaining):
        if quantity:
            if 'radius' in data['pieces'][i]:
                proxies.append(dict(id=f'proxy{len(proxies)}',quantity=quantity,radius=data['pieces'][i]['radius']))
                children.append([dict(original_type=i,rotation=0.,translation=[0.,0.])])
            else:
                vertices,mapping=single_proxy(data['pieces'][i],i)
                proxies.append(dict(id=f'proxy{len(proxies)}',quantity=quantity,vertices=vertices));children.append(mapping)
    actual=Counter()
    for proxy,mapping in zip(proxies,children):
        for child in mapping:actual[child['original_type']]+=proxy['quantity']
    if actual!=Counter({i:p['quantity'] for i,p in enumerate(data['pieces'])}):raise ValueError('Pairing changed type quantities')
    return dict(data=dict(L=data['L'],W=data['W'],pieces=proxies),children=children,
        metrics=dict(original_piece_count=sum(p['quantity'] for p in data['pieces']),
            proxy_piece_count=sum(p['quantity'] for p in proxies),paired_piece_count=paired_count,selected=selected))


def build_proxy_plan(data,seconds=8,paired=True):
    start=time.perf_counter();deadline=start+seconds
    if not paired:
        plan=assemble(data,[]);plan['metrics'].update(seconds=time.perf_counter()-start,candidates=0,mode='mrr_only');return plan
    cache=[_piece_cache(p) for p in data['pieces']]
    pairs=[(i,j) for i in range(len(cache)) for j in range(i,len(cache))
           if i!=j or data['pieces'][i]['quantity']>=2]
    pairs.sort(key=lambda ij:-(cache[ij[0]]['box_area']+cache[ij[1]]['box_area']-cache[ij[0]]['area']-cache[ij[1]]['area']))
    def job(ij):
        if time.perf_counter()>=deadline:return None
        return find_pair(data['pieces'],*ij,deadline,cache)
    with ThreadPoolExecutor(max_workers=3) as pool:results=list(pool.map(job,pairs))
    candidates=[p for p in results if p]
    plan=assemble(data,candidates)
    plan['metrics'].update(seconds=time.perf_counter()-start,candidates=len(candidates),
        type_pairs=len(pairs),completed_before_deadline=time.perf_counter()<=deadline,mode='paired_mrr',
        density_min=DENSITY_MIN,gain_min=GAIN_MIN,gap=PAIR_GAP)
    return plan


def expand_items(data,plan,items):
    result=[]
    for item in items:
        parent=item['transformation'];angle=parent['rotation']
        for child in plan['children'][item['item_id']]:
            original_type=child['original_type']
            translation=b.core.transform([child['translation']],angle,parent['translation'])[0]
            rotation=0. if 'radius' in data['pieces'][original_type] else (angle+child['rotation'])%360
            result.append(dict(item_id=original_type,transformation=dict(rotation=float(rotation),translation=translation.tolist())))
    return result
