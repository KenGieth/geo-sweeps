"""Local math/quantity contracts; grid-search tests are executed on Actions."""
import importlib,math
from collections import Counter
import numpy as np
import pytest


def test_transform_expansion_preserves_composition_and_circle_orientation():
    m=importlib.import_module('e2e_pairs')
    data=dict(pieces=[dict(id='poly',quantity=1,vertices=[[0,0],[1,0],[0,1]]),dict(id='circle',quantity=1,radius=2)])
    plan=dict(children=[[dict(original_type=0,rotation=180,translation=[10,20]),dict(original_type=1,rotation=55,translation=[30,40])]])
    items=[dict(item_id=0,transformation=dict(rotation=90,translation=[100,200]))]
    out=m.expand_items(data,plan,items)
    assert out[0]['transformation']==dict(rotation=270.,translation=[80.,210.])
    assert out[1]['transformation']==dict(rotation=0.,translation=[60.,230.])


def test_mrr_single_proxy_is_rigid_and_has_short_vertical_extent():
    m=importlib.import_module('e2e_pairs');b=m.b
    raw=b.core.transform([[0,0],[100,0],[100,10],[0,10]],37,[1000,2000]).tolist()
    piece=dict(id='p',quantity=1,vertices=raw)
    proxy,children=m.single_proxy(piece,0)
    v=np.asarray(proxy)
    assert abs(np.ptp(v[:,1])-10)<1e-8
    transformed=b.core.transform(raw,children[0]['rotation'],children[0]['translation'])
    assert m.Polygon(transformed).symmetric_difference(m.Polygon(v)).area<1e-6


def test_allocator_preserves_types_and_odd_quantities():
    m=importlib.import_module('e2e_pairs')
    data=dict(L=6000,W=1500,pieces=[dict(id='p',quantity=3,vertices=[[0,0],[100,0],[0,100]])])
    candidate=dict(types=[0,0],density=.98,gain=.49,internal_gap=1.025,
        vertices=[[0,0],[200,0],[0,200]],
        children=[dict(original_type=0,rotation=0,translation=[0,0]),dict(original_type=0,rotation=180,translation=[200,200])])
    plan=m.assemble(data,[candidate])
    assert len(plan['data']['pieces'])==2 and plan['metrics']['paired_piece_count']==2
    actual=Counter()
    for p,children in zip(plan['data']['pieces'],plan['children']):
        for child in children:actual[child['original_type']]+=p['quantity']
    assert actual==Counter({0:3})


def test_mrr_plan_keeps_circle_quantities_without_grid_search():
    m=importlib.import_module('e2e_pairs')
    plan=m.build_proxy_plan(dict(L=6000,W=1500,pieces=[dict(id='c',quantity=3,radius=10)]),paired=False)
    assert plan['metrics']['paired_piece_count']==0 and plan['data']['pieces'][0]['quantity']==3


def test_grid_builder_certifies_unpacked_original_triangles_on_actions():
    m=importlib.import_module('e2e_pairs')
    data=dict(L=6000,W=1500,pieces=[dict(id='a',quantity=1,vertices=[[0,0],[100,0],[0,100]]),dict(id='b',quantity=1,vertices=[[0,0],[100,0],[0,100]])])
    plan=m.build_proxy_plan(data,seconds=4)
    items=m.expand_items(data,plan,[dict(item_id=i,transformation=dict(rotation=0,translation=[0,0])) for i in range(len(plan['children']))])
    out=m.b.to_output(data,m.b.st.warm_doc(data,items,1))
    assert plan['metrics']['paired_piece_count']==2 and m.b.judge(data,out)['n']==1
    assert m.b.safety.margin_audit(data,out)['margin_ok']


def test_grid_triangle_pair_is_dense_and_clear_on_actions():
    m=importlib.import_module('e2e_pairs')
    pieces=[dict(id='a',quantity=1,vertices=[[0,0],[100,0],[0,100]]),dict(id='b',quantity=1,vertices=[[0,0],[100,0],[0,100]])]
    candidate=m.find_pair(pieces,0,1,m.time.perf_counter()+4)
    assert candidate is not None and candidate['density']>.9 and candidate['gain']>.4
    assert candidate['internal_gap']>=1.02
    plan=m.assemble(dict(L=6000,W=1500,pieces=pieces),[candidate])
    assert len(plan['data']['pieces'])==1 and plan['metrics']['paired_piece_count']==2


def test_grid_rectangles_are_not_grouped_without_space_gain_on_actions():
    m=importlib.import_module('e2e_pairs')
    p=dict(id='a',quantity=2,vertices=[[0,0],[100,0],[100,100],[0,100]])
    candidate=m.find_pair([p],0,0,m.time.perf_counter()+4)
    assert candidate is not None
    plan=m.assemble(dict(L=6000,W=1500,pieces=[p]),[candidate])
    assert plan['metrics']['paired_piece_count']==0
