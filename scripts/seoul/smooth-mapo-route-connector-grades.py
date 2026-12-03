"""Build an isolated elevation experiment that preserves road and junction locations."""
import argparse
from collections import defaultdict
import gzip
from hashlib import sha256
import json
from math import ceil, isfinite
from pathlib import Path
import xml.etree.ElementTree as ET

from _output import write_json


def evaluate(coefficients, distance):
    a,b,c,d=coefficients
    return ((d*distance+c)*distance+b)*distance+a, (3*d*distance+2*c)*distance+b


def shifted(coefficients,distance):
    a,b=evaluate(coefficients,distance)
    _,_,c,d=coefficients
    return a,b,c+3*d*distance,d


def hermite(a,b,ga,gb,length):
    chord=(b-a)/length
    return a,ga,(3*chord-2*ga-gb)/length,(ga+gb-2*chord)/(length*length)


def polynomial(road):
    rows=road.findall('elevationProfile/elevation')
    if len(rows)!=1 or float(rows[0].get('s'))!=0.:
        return None
    return tuple(float(rows[0].get(key)) for key in 'abcd')


def values(coefficients, delta):
    distance,grade=evaluate(coefficients,delta)
    _,_,c,d=coefficients
    curvature=abs(2*c+6*d*delta)/((1+grade*grade)**1.5)
    return distance,grade,curvature


def patch(base,length,side,grade,span,displacement,max_curvature):
    offset=0. if side=='start' else length-span
    before,slope_before=evaluate(base,offset)
    after,slope_after=evaluate(base,offset+span)
    g0,g1=(grade,slope_after) if side=='start' else (slope_before,grade)
    replacement=hermite(before,after,g0,g1,span)
    steps=max(ceil(span/.025),1)
    bump=curvature=peak=old_peak=0.
    for i in range(steps+1):
        local=span*i/steps
        original,old_grade=evaluate(base,offset+local)
        height,new_grade,bend=values(replacement,local)
        bump=max(bump,abs(height-original))
        curvature=max(curvature,bend)
        old_peak=max(old_peak,abs(old_grade))
        peak=max(peak,abs(new_grade))
    if bump>displacement or curvature>max_curvature or peak > max(.20,old_peak)+1.e-6:
        return None
    return {'offset_m':offset,'length_m':span,'new_height_coefficients':replacement,'max_displacement_m':bump,
            'peak_grade_after':peak,'peak_grade_before':old_peak,'max_vertical_curvature_inverse_m':curvature}


def neighbor_gradient(roads,road,side):
    direction='predecessor' if side=='start' else 'successor'
    edge=road.find(f'link/{direction}')
    if edge is None or edge.get('elementType')!='road':
        return None
    other=roads.get(int(edge.get('elementId')))
    if other is None or other.get('junction')!='-1':
        return None
    sample=polynomial(other)
    at=edge.get('contactPoint')
    if sample is None or at not in ('start','end'):
        return None
    distance=0. if at=='start' else float(other.get('length'))
    _,grade=evaluate(sample,distance)
    natural='end' if side=='start' else 'start'
    return grade if at==natural else -grade


def stages(source, audit, move_limit, max_curvature):
    document=ET.fromstring(source)
    roads={int(road.get('id')):road for road in document.findall('road')}
    proposals=defaultdict(set)
    source_hash = sha256(source).hexdigest()
    if audit['fixture_sha256'] != source_hash:
        raise ValueError('The native report must come from the exact input OpenDRIVE.')
    for row in audit['elevation_continuity']['joins_above_pitch_threshold']:
        for entering,key in ((False,row['source']),(True,row['target'])):
            road,lane=key
            if roads[road].get('junction')!='-1':
                proposals[road].add('start' if entering==(lane<0) else 'end')
    accepted=[]; guarded=[]
    for identity, ends in sorted(proposals.items()):
        road=roads[identity]
        length=float(road.get('length'))
        original=polynomial(road)
        picks={}
        for side in sorted(ends):
            gradient=neighbor_gradient(roads,road,side)
            if original is None or gradient is None or length<2.:
                guarded.append({'road_id':identity,'endpoint':side,'cause':'no_single_source_profile_and_neighbor'})
                continue
            longest=min(6.,length*.48)
            spans=[longest-i*.20 for i in range(ceil((longest-1.)/.20)) if longest-i*.20>=1.]
            for span in spans:
                proposal=patch(original,length,side,gradient,span,move_limit,max_curvature)
                if proposal:
                    picks[side]={**proposal,'adjacent_source_grade':gradient,'road_id':identity,'endpoint':side}
                    break
            if side not in picks:
                guarded.append({'road_id':identity,'endpoint':side,'cause':'displacement_grade_or_curvature_limit'})
        if not picks:
            continue
        middle_offset=picks['start']['length_m'] if 'start' in picks else 0.
        segments=[(middle_offset,shifted(original,middle_offset))]
        segments += [(value['offset_m'], value['new_height_coefficients']) for value in picks.values()]
        profile=road.find('elevationProfile')
        for row in list(profile):
            profile.remove(row)
        for offset,shape in sorted(segments):
            ET.SubElement(profile,'elevation',{'s':f'{offset:.12g}',**{k:f'{v:.12g}' for k,v in zip('abcd',shape)}})
        accepted.extend(picks.values())
    result=ET.tostring(document,encoding='utf-8',xml_declaration=True)
    return result,{'initial_source_sha256':source_hash,'prototype_sha256':sha256(result).hexdigest(),
                   'accepted_connectors':len({r['road_id'] for r in accepted}),'accepted_ends':accepted,
                   'guarded_ends':guarded,'maximum_point_displacement_m':move_limit,
                   'maximum_vertical_curvature_inverse_m':max_curvature}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--native-audit',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--max-displacement-m',type=float,default=.25)
    parser.add_argument('--max-curvature-inverse-m',type=float,default=.09)
    args=parser.parse_args()
    if args.output.exists() or args.report.exists():
        raise FileExistsError('Choose new prototype and report paths.')
    if any(not isfinite(limit) or limit <= 0. for limit in (args.max_displacement_m, args.max_curvature_inverse_m)):
        parser.error('Choose positive displacement and vertical curvature limits.')
    payload = args.source.read_bytes()
    if args.source.suffix == '.gz':
        payload = gzip.decompress(payload)
    result, report = stages(payload,json.loads(args.native_audit.read_text()),args.max_displacement_m,args.max_curvature_inverse_m)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_bytes(gzip.compress(result,mtime=0) if args.output.suffix == '.gz' else result)
    write_json(args.report,report)
    print('Applied',len(report['accepted_ends']),'connector endpoints;',len(report['guarded_ends']),'guarded.')
    for row in report['accepted_ends']: print(row['road_id'],row['endpoint'],row['length_m'],row['max_displacement_m'],row['max_vertical_curvature_inverse_m'])


if __name__=='__main__': main()
