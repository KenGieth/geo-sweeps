//! Own fixed-layout complete-kit insertion, using unmodified MPL-2.0 jagua-rs.
//! No Sparrow heuristic parameters and no competitor source or constants.
use anyhow::{Result, Context, ensure};
use jagua_rs::collision_detection::{CDEngine, CDEConfig};
use jagua_rs::collision_detection::hazards::{BasicHazardEntity as E, Hazard};
use jagua_rs::collision_detection::hazards::filter::NoFilter;
use jagua_rs::geometry::fail_fast::SPSurrogateConfig;
use jagua_rs::geometry::primitives::{SPolygon, Point, Rect};
use jagua_rs::geometry::Transformation;
use jagua_rs::geometry::geo_traits::Transformable;
use jagua_rs::geometry::shape_modification::{offset_shape, ShapeModifyMode};
use serde_json::{Value, json};
use std::{fs, sync::{Arc, atomic::{AtomicBool, Ordering}}, time::{Instant,Duration}};

const GAP:f32=1.021; // unchanged control90 construction separation
#[derive(Clone)]
struct Variant { angle:f64, polygon:SPolygon, bounds:[f64;4] }
#[derive(Clone)]
struct Piece { raw:Value, area:f64, variants:Vec<Variant> }
struct Rng(u64);
impl Rng {
    fn next(&mut self)->u64 {self.0^=self.0<<13;self.0^=self.0>>7;self.0^=self.0<<17;self.0}
    fn unit(&mut self)->f64 {(self.next()>>11) as f64/((1u64<<53) as f64)}
}
fn vertices(value:&Value)->Result<Vec<[f64;2]>> {
    if let Some(r)=value.get("radius") {
        let radius=r.as_f64().context("radius")?;
        let center=value.get("center").and_then(Value::as_array);
        let (x,y)=center.map(|v|(v[0].as_f64().unwrap(),v[1].as_f64().unwrap())).unwrap_or((0.,0.));
        // Circumscribed polygon: conservative for a true circle, not inscribed.
        let rr=radius/(std::f64::consts::PI/128.).cos();
        Ok((0..128).map(|j|{let a=j as f64*std::f64::consts::TAU/128.;[x+rr*a.cos(),y+rr*a.sin()]}).collect())
    } else {
        value["vertices"].as_array().context("vertices")?.iter().map(|v|Ok([v[0].as_f64().context("x")?,v[1].as_f64().context("y")?])).collect()
    }
}
fn polygon(points:&[[f64;2]])->Result<SPolygon> {
    SPolygon::new(points.iter().map(|p|Point(p[0] as f32,p[1] as f32)).collect())
}
fn bounds(points:&[[f64;2]])->[f64;4] {
    points.iter().fold([f64::INFINITY,f64::INFINITY,f64::NEG_INFINITY,f64::NEG_INFINITY],|b,p|[b[0].min(p[0]),b[1].min(p[1]),b[2].max(p[0]),b[3].max(p[1])])
}
fn rotate(points:&[[f64;2]],a:f64)->Vec<[f64;2]> {
    let (s,c)=a.sin_cos();points.iter().map(|p|[c*p[0]-s*p[1],s*p[0]+c*p[1]]).collect()
}
fn piece(raw:&Value)->Result<Piece> {
    let points=vertices(raw)?;
    let area=if let Some(r)=raw.get("radius"){std::f64::consts::PI*r.as_f64().unwrap().powi(2)}
        else {(0..points.len()).map(|i|{let p=points[i];let q=points[(i+1)%points.len()];p[0]*q[1]-p[1]*q[0]}).sum::<f64>().abs()/2.};
    let mut angles=vec![0.,std::f64::consts::FRAC_PI_2,std::f64::consts::PI,3.*std::f64::consts::FRAC_PI_2];
    if raw.get("radius").is_none() {
        // Geometry-derived edge alignments, plus free-rotation coverage.
        let stride=(points.len()/16).max(1);
        for i in (0..points.len()).step_by(stride) {
            let p=points[i];let q=points[(i+1)%points.len()];let a=-(q[1]-p[1]).atan2(q[0]-p[0]);
            angles.extend([a,a+std::f64::consts::PI]);
        }
        for j in 0..16 {angles.push(j as f64*std::f64::consts::TAU/16.);}
    }
    let mut variants=vec![];let mut used=vec![];
    for a in angles {
        let a=a.rem_euclid(std::f64::consts::TAU);
        if used.iter().any(|b:&f64|(*b-a).abs()<1e-8){continue}used.push(a);
        let rotated=rotate(&points,a);let shape=polygon(&rotated)?;
        let inflated=offset_shape(&shape,ShapeModifyMode::Inflate,GAP/2.)?;
        variants.push(Variant{angle:a,polygon:inflated,bounds:bounds(&rotated)});
    }
    Ok(Piece{raw:raw.clone(),area,variants})
}
fn placement(piece:&Piece,variant:&Variant,tx:f64,ty:f64,set_id:u64)->Result<Value> {
    if piece.raw.get("radius").is_some() {Ok(json!({"set_id":set_id,"piece_id":piece.raw["id"],"center":[tx,ty]}))}
    else {let pts=rotate(&vertices(&piece.raw)?,variant.angle);let pts:Vec<_>=pts.iter().map(|p|[p[0]+tx,p[1]+ty]).collect();
        Ok(json!({"set_id":set_id,"piece_id":piece.raw["id"],"vertices":pts}))}
}
fn try_kit(base:&CDEngine, pieces:&[Piece], old_boxes:&[[f64;4]], width:f64,height:f64,seed:u64,
           target:u64, deadline:Instant,stop:&AtomicBool)->Result<Option<(Vec<Value>,u64)>> {
    let mut rng=Rng(seed.max(1));let mut queries=0u64;
    while Instant::now()<deadline && !stop.load(Ordering::Relaxed) {
        let mut cde=base.clone();let mut boxes=old_boxes.to_vec();let mut placed=vec![];let mut failed=false;
        for piece in pieces {
            let rotation_shift=(rng.next() as usize)%piece.variants.len();let mut found=None;
            let bbox_shift=(rng.next() as usize)%boxes.len().max(1);
            'orientations:for j in 0..piece.variants.len() {
                let variant=&piece.variants[(j+rotation_shift)%piece.variants.len()];let b=variant.bounds;
                let w=b[2]-b[0];let h=b[3]-b[1];if w>width || h>height {continue}
                let mut positions=vec![[0.,0.],[width-w,0.],[0.,height-h],[width-w,height-h]];
                for m in 0..boxes.len() {
                    let q=boxes[(m+bbox_shift)%boxes.len()];let g=GAP as f64;
                    positions.extend([[q[2]+g,q[1]],[q[0]-w-g,q[1]], [q[0],q[3]+g],[q[0],q[1]-h-g],
                        [q[2]+g,q[3]-h],[q[0]-w-g,q[3]-h],[q[2]-w,q[3]+g],[q[2]-w,q[1]-h-g]]);
                }
                // Adaptive uniform coverage avoids restricting insertion to the tail.
                let step=(w.min(h)/3.).max(1.);let cols=((width-w)/step).ceil().max(1.) as usize;
                let rows=((height-h)/step).ceil().max(1.) as usize;let total=(cols*rows).clamp(64,8192);
                for _ in 0..total {positions.push([rng.unit()*(width-w),rng.unit()*(height-h)]);}
                for pos in positions {
                    if queries%128==0 && (Instant::now()>=deadline || stop.load(Ordering::Relaxed)){return Ok(None)}queries+=1;
                    if pos[0]<0. || pos[1]<0. || pos[0]+w>width || pos[1]+h>height {continue}
                    let (tx,ty)=(pos[0]-b[0],pos[1]-b[1]);
                    let shape=variant.polygon.transform_clone(&Transformation::from_translation((tx as f32,ty as f32)));
                    if !cde.detect_poly_collision(&shape,&NoFilter) {
                        let value=placement(piece,variant,tx,ty,target)?;
                        cde.register_hazard(Hazard::new(E::Hole{idx:old_boxes.len()+placed.len()},Arc::new(shape)));
                        found=Some((value,[pos[0],pos[1],pos[0]+w,pos[1]+h]));break 'orientations;
                    }
                }
            }
            if let Some((value,box_))=found {placed.push(value);boxes.push(box_)}else{failed=true;break}
        }
        if !failed {return Ok(Some((placed,queries)))}
    }
    Ok(None)
}
fn main()->Result<()> {
    let args:Vec<_>=std::env::args().collect();ensure!(args.len()==7,"input incumbent candidate seconds seed target");
    let start=Instant::now();let seconds:f64=args[4].parse()?;ensure!(seconds.is_finite()&&seconds>0.&&seconds<=120.,"seconds");
    let deadline=start+Duration::from_secs_f64(seconds);let seed:u64=args[5].parse()?;let target:u64=args[6].parse()?;
    let data:Value=serde_json::from_slice(&fs::read(&args[1])?)?;let old:Value=serde_json::from_slice(&fs::read(&args[2])?)?;
    let (width,height)=(data["L"].as_f64().context("L")?,data["W"].as_f64().context("W")?);
    let outer=polygon(&[[-GAP as f64/2.,-GAP as f64/2.],[width+GAP as f64/2.,-GAP as f64/2.],
        [width+GAP as f64/2.,height+GAP as f64/2.],[-GAP as f64/2.,height+GAP as f64/2.]])?;
    let config=CDEConfig{item_surrogate_config:SPSurrogateConfig{n_pole_limits:[(0,0.);3],ff_pole_area_ratio:0.}};
    let mut hazards=vec![Hazard::new(E::Exterior,Arc::new(outer.clone()))];let mut boxes=vec![];
    for (i,placed) in old["placements"].as_array().context("placements")?.iter().enumerate() {
        let mut posed=placed.clone();
        if posed.get("center").is_some() {
            let raw=data["pieces"].as_array().unwrap().iter().find(|p|p["id"]==placed["piece_id"]).context("piece_id")?;
            posed["radius"]=raw["radius"].clone();
        }
        let pts=vertices(&posed)?;boxes.push(bounds(&pts));
        let shape=offset_shape(&polygon(&pts)?,ShapeModifyMode::Inflate,GAP/2.)?;
        hazards.push(Hazard::new(E::Hole{idx:i},Arc::new(shape)));
        if Instant::now()>=deadline {println!("{{\"status\":\"preprocess_timeout\"}}");return Ok(())}
    }
    let base=CDEngine::new(Rect::try_new(-GAP/2.,-GAP/2.,width as f32+GAP/2.,height as f32+GAP/2.)?.inflate_to_square(),hazards,config);
    let mut pieces=vec![];
    for raw in data["pieces"].as_array().context("pieces")? {
        let p=piece(raw)?;for _ in 0..raw["quantity"].as_u64().context("quantity")? {pieces.push(p.clone());}
    }
    pieces.sort_by(|a,b|b.area.total_cmp(&a.area));let stop=AtomicBool::new(false);
    let result=std::thread::scope(|scope| {
        let jobs:Vec<_>=(0u64..3).map(|worker|{let base=&base;let pieces=&pieces;let boxes=&boxes;let stop=&stop;
            scope.spawn(move||{let result=try_kit(base,pieces,boxes,width,height,seed.wrapping_add(worker.wrapping_mul(0x9e3779b97f4a7c15)),target,deadline,stop);
                if matches!(result,Ok(Some(_))){stop.store(true,Ordering::Relaxed);}result})}).collect();
        let mut found=None;for job in jobs {if let Some(r)=job.join().expect("worker panic")? {if found.is_none(){found=Some(r)}}}Ok::<_,anyhow::Error>(found)
    })?;
    if let Some((added,queries))=result {
        let mut output=old.clone();output["placements"].as_array_mut().unwrap().extend(added);
        let tmp=format!("{}.tmp",args[3]);fs::write(&tmp,serde_json::to_vec(&output)?)?;fs::rename(tmp,&args[3])?;
        println!("{}",json!({"status":"complete_kit","target":target,"queries":queries,"elapsed":start.elapsed().as_secs_f64(),"old_fixed":true}));
    } else {println!("{}",json!({"status":"no_complete_kit","elapsed":start.elapsed().as_secs_f64()}));}
    Ok(())
}
