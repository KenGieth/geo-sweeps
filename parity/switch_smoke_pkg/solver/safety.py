"""Scoped construction clearance and checked rigid perturbations; checker unchanged."""
from contextlib import contextmanager
import copy
import math
from pathlib import Path
import sys
import time
import numpy as np
from shapely.geometry import Point,Polygon,box
from shapely.strtree import STRtree

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'checker'))
from checker import check,parse_instance,fit_proper_rotation

@contextmanager
def construction_gap(gap,native,core):
    if not math.isfinite(gap) or gap<1.:raise ValueError('Construction clearance must be finite and >=1mm')
    old_build,old_baseline=native.build_instance,core.baseline
    old_gap,old_safe=core.GAP,core.SAFE_GAP
    trace={'build_gaps':[],'baseline_output':None}
    def build(*args,**kwargs):
        instance=old_build(*args,**kwargs)
        instance['parameters']['item_item_minimum_spacing']=float(gap)
        trace['build_gaps'].append(float(gap))
        return instance
    def baseline(data):
        core.GAP=float(gap)
        try:output,meta=old_baseline(data)
        finally:core.GAP=old_gap
        if trace['baseline_output'] is None:trace['baseline_output']=copy.deepcopy(output)
        return output,meta
    native.build_instance=build;core.baseline=baseline
    core.SAFE_GAP=max(1.01,float(gap)) if gap>1 else old_safe
    try:yield trace
    finally:
        native.build_instance,core.baseline=old_build,old_baseline
        core.GAP,core.SAFE_GAP=old_gap,old_safe

def margin_audit(data,output,required=1.0001,search_radius=1.05):
    if not math.isfinite(required) or required<1:raise ValueError('Margin must not weaken the checker')
    verdict=check(data,output)
    if not verdict['valid']:return {'checker_valid':False,'margin_ok':False,'minimum_gap_lower_bound_mm':None,'checker_errors':verdict['errors']}
    instance=parse_instance(data);objects=[];proxies=[]
    for placed in output['placements']:
        piece=instance.pieces[placed['piece_id']]
        if piece.radius is not None:
            geometry=Point(placed['center']);radius=piece.radius
            x,y=placed['center'];proxy=box(x-radius,y-radius,x+radius,y+radius)
        else:
            fitted,_=fit_proper_rotation(piece.points,np.asarray(placed['vertices']))
            geometry=Polygon(fitted);radius=0.;proxy=geometry
        objects.append((geometry,radius));proxies.append(proxy)
    if len(objects)<2:return {'checker_valid':True,'margin_ok':True,'minimum_gap_lower_bound_mm':None,'nearby_pairs':0,'scope':'No pair exists'}
    radius=max(float(search_radius),required);tree=STRtree(proxies);observed=None;count=0
    for i,proxy in enumerate(proxies):
        a,b,c,d=proxy.bounds
        for j in tree.query(box(a-radius,b-radius,c+radius,d+radius)):
            if j<=i:continue
            first,ar=objects[i];second,br=objects[int(j)]
            distance=max(0.,float(first.distance(second))-ar-br);count+=1
            observed=distance if observed is None else min(observed,distance)
    lower=radius if observed is None else min(radius,observed)
    return {'checker_valid':True,'margin_ok':lower>=required,'minimum_gap_lower_bound_mm':lower,
            'nearby_minimum_observed_mm':observed,'nearby_pairs':count,'search_radius_mm':radius,
            'scope':'Certified lower bound; pairs outside expanded bounding boxes are farther than search radius'}

def micro_jitter(data,output,seed=42,deadline=None):
    verdict=check(data,output)
    if not verdict['valid']:raise ValueError('Cannot perturb an invalid incumbent')
    indices=[i for i,p in enumerate(output['placements']) if 'vertices' in p]
    if not indices:return copy.deepcopy(output),{'applied':False,'reason':'No polygon placements','changed_polygons':0}
    ranks=np.random.default_rng(seed).permutation(len(indices))
    fractions=(2*(ranks+.5)/len(indices)-1) if len(indices)>1 else np.array([1.])
    for amplitude in (1e-6,5e-7,1e-7):
        if deadline is not None and time.perf_counter()>=deadline:break
        candidate=copy.deepcopy(output);fits=True;changed=0
        for rank,index in enumerate(indices):
            points=np.asarray(output['placements'][index]['vertices'],dtype=float)
            center=np.asarray(Polygon(points).centroid.coords[0]);angle=float(amplitude*fractions[rank])
            cosine,sine=math.cos(angle),math.sin(angle)
            transformed=(points-center)@np.array([[cosine,sine],[-sine,cosine]])+center
            low,high=transformed.min(axis=0),transformed.max(axis=0)
            if high[0]-low[0]>data['L'] or high[1]-low[1]>data['W']:fits=False;break
            shift=np.maximum(-low,0.)
            shift=np.minimum(shift,np.array([data['L'],data['W']])-high)
            if angle!=0. or np.any(shift!=0.):changed+=1
            candidate['placements'][index]['vertices']=(transformed+shift).tolist()
        if not fits:continue
        audit=margin_audit(data,candidate)
        if audit['checker_valid'] and audit['margin_ok']:
            assert check(data,candidate)['n']==verdict['n']
            return candidate,{'applied':True,'changed_polygons':changed,'max_abs_angle_rad':float(np.max(np.abs(amplitude*fractions))),'margin':audit}
    return copy.deepcopy(output),{'applied':False,'reason':'No bounded rigid perturbation passed the unchanged checker and margin gate','changed_polygons':0}
