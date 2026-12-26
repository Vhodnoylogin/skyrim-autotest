"""Validate and compare native SE projections of a pinned bone segment."""

import math

from .actor_domain import bounded
from .semantic_companion import json_equal


CAPABILITY = 'bone-segment-aabb/1'
TARGET = 'bone-segment'
WIRE_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['bones', 'paddingGameUnits'],
    'properties': {
        'bones': {'type': 'array', 'minItems': 2, 'maxItems': 2,
                  'items': {'type': 'string', 'minLength': 1, 'maxLength': 128}},
        'paddingGameUnits': {'type': 'number', 'minimum': 0.25, 'maximum': 128.0},
    },
}


def _bone(name):
    return (type(name) is str and bool(name.strip()) and name.isprintable()
            and len(name.encode('utf-8')) <= 128)


def validate(region):
    if type(region) is not dict or set(region) != {'bones', 'paddingGameUnits', 'distanceGameUnits',
            'imageWidthPixels', 'imageHeightPixels', 'minimumAnchorSpanPixels', 'maximumAnchorDriftPixels'}:
        raise ValueError('Bone segment framing requires anchors, padding, distance and exact raster criteria')
    bones = region['bones']
    if type(bones) is not list or len(bones) != 2 or not all(_bone(name) for name in bones) or bones[0] == bones[1]:
        raise ValueError('Bone segment framing needs two distinct exact bone names')
    bounded(region['paddingGameUnits'], .25, 128)
    bounded(region['distanceGameUnits'], 12, 1200)
    width, height = (region[key] for key in ('imageWidthPixels', 'imageHeightPixels'))
    if any(type(value) is not int or not 320 <= value <= 8192 for value in (width, height)):
        raise ValueError('Bone segment framing requires a bounded exact original raster')
    bounded(region['minimumAnchorSpanPixels'], 20, math.hypot(width, height))
    bounded(region['maximumAnchorDriftPixels'], .01, 2)


def require_policy(region, policy):
    if not policy or policy.get('regionProjection') != CAPABILITY:
        raise ValueError('Bone segment framing requires the pinned SE regional projection capability')
    if not set(region['bones']) <= set(policy['pose']['bones']):
        raise ValueError('Both region anchors must be included in the pinned third-person pose policy')


def wire(region):
    return {key: region[key] for key in ('bones', 'paddingGameUnits')}


def _triple(value, limit):
    if type(value) is not list or len(value) != 3:
        raise ValueError('Native region projection requires finite three-component vectors')
    return [bounded(item, -limit, limit) for item in value]


def _projection(value):
    if type(value) is not dict or set(value) != {'projected', 'uvDepth'} or type(value['projected']) is not bool:
        raise ValueError('Native region projection has an invalid point status')
    return _triple(value['uvDepth'], 1e12)


def snapshot(value, request):
    region = value.get('regionProjection')
    if (type(region) is not dict or set(region) != {'bones', 'corners', 'paddingGameUnits'}
            or not json_equal(region['paddingGameUnits'], request['paddingGameUnits'])):
        raise ValueError('Exact native region projection is unavailable')
    bones, corners = region['bones'], region['corners']
    if type(bones) is not list or len(bones) != 2 or type(corners) is not list or len(corners) != 8:
        raise ValueError('Native region projection needs two anchors and eight enclosing corners')
    positions = []
    for expected, entry in zip(request['bones'], bones):
        if type(entry) is not dict or set(entry) != {'name', 'position', 'projected'} or entry['name'] != expected:
            raise ValueError('Native region projection returned different bone anchors')
        positions.append(_triple(entry['position'], 1e7))
        _projection(entry['projected'])
    if math.dist(*positions) < .1:
        raise ValueError('Native region projection has coincident bone anchors')
    for point in corners:
        _projection(point)
    return region, positions


def centre(value, region):
    _, positions = snapshot(value, wire(region))
    return [(a + b) / 2 for a, b in zip(*positions)]


def require_pose(value, region, pose, tolerance):
    _, positions = snapshot(value, wire(region))
    for name, position in zip(region['bones'], positions):
        other = pose['bones'][name]['world']['translation']
        if math.dist(position, _triple(other, 1e7)) > tolerance:
            raise ValueError('Native region anchors differ from the sampled third-person pose')


def compare(current, baseline, region):
    points = current['projectedPointsPixels']
    prior = baseline.get('projectedPointsPixels')
    if (baseline.get('contract') != CAPABILITY or baseline.get('declaredRasterPixels') != current['declaredRasterPixels']
            or type(prior) is not list or len(prior) != len(points)):
        raise ValueError('Baseline does not contain the exact native region projection')
    drift = max(math.dist(now, old) for now, old in zip(points, prior))
    if not math.isfinite(drift) or drift > region['maximumAnchorDriftPixels']:
        raise ValueError('Projected bone segment drift exceeds the comparison baseline')
    return drift


def measure(value, region, margin, baseline=None):
    if not json_equal(value.get('camera', {}).get('viewport'), [0, 1, 1, 0]):
        raise ValueError('Bone segment projection requires the full native viewport')
    projected, _ = snapshot(value, wire(region))
    width, height = region['imageWidthPixels'], region['imageHeightPixels']
    points = [entry['projected'] for entry in projected['bones']] + projected['corners']
    pixels = []
    for point in points:
        u, v, depth = point['uvDepth']
        if point['projected'] is not True or depth <= 0 or not margin <= u <= 1 - margin or not margin <= v <= 1 - margin:
            raise ValueError('Native bone segment is behind the camera or outside the fixed frame margin')
        pixels.append([u * width, v * height])
    span = math.dist(pixels[0], pixels[1])
    if span < region['minimumAnchorSpanPixels']:
        raise ValueError('Projected bone segment is smaller than the declared pixel span')
    measurement = {'contract': CAPABILITY, 'declaredRasterPixels': [width, height], 'projectedPointsPixels': pixels,
                   'anchorSpanPixels': span}
    measurement['maximumObservedDriftPixels'] = compare(measurement, baseline, region) if baseline is not None else 0.0
    return measurement


def require_original(info, region):
    if (info['width'], info['height']) != (region['imageWidthPixels'], region['imageHeightPixels']):
        raise ValueError('Original PNG dimensions differ from the declared region raster')
