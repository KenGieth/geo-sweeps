"""Load only the pinned MIT upstream curve methods, without 3D/simulation imports."""
import ast
from functools import lru_cache
import hashlib
from types import SimpleNamespace
import urllib.request
import numpy as np
import svgpathtools as svgpath

REV="985b4e10198064539f79c832c7b5f0db266e6ae4"
BASE=f"https://raw.githubusercontent.com/fittedgenes/GarmentCode-Nesting/{REV}/"
def relative(start,end,point):
    a,b=np.asarray(start),np.asarray(end);edge=b-a
    return a+point[0]*edge+point[1]*np.array([-edge[1],edge[0]])

@lru_cache(maxsize=1)
def loader():
    files={}
    for path in ("pygarment/pattern/core.py","nesting/data/path_extractor.py"):
        with urllib.request.urlopen(BASE+path,timeout=60) as r: files[path]=r.read()
    core=ast.parse(files["pygarment/pattern/core.py"])
    extractor=ast.parse(files["nesting/data/path_extractor.py"])
    def selected(tree,name,methods,bases):
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==name)
        cls.body=[n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name in methods]
        cls.bases=bases;cls.decorator_list=[]
        if len(cls.body)!=len(methods):raise ValueError("Upstream curve interface changed")
        return cls
    parent=selected(core,"BasicPattern",{"_edge_as_curve"},[])
    child=selected(extractor,"PatternPathExtractor",{"_flip_y","_edge_as_curve"},[ast.Name(id="BasicPattern",ctx=ast.Load())])
    module=ast.fix_missing_locations(ast.Module(body=[parent,child],type_ignores=[]))
    namespace={"np":np,"svgpath":svgpath,
               "utils":SimpleNamespace(rel_to_abs_2d=relative,list_to_c=lambda points:np.asarray(points)[...,0]+1j*np.asarray(points)[...,1])}
    exec(compile(module,"pinned-upstream-curve-methods","exec"),namespace)
    return namespace["PatternPathExtractor"](),{p:hashlib.sha256(b).hexdigest() for p,b in files.items()}

def curve(vertices,edge):
    instance,_=loader()
    return instance._edge_as_curve(vertices,edge)

