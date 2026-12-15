"""Rank already verified two-frame comparisons. Report quality, never rewrite captures."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

from . import photo_archive
from .assisted_capture import image_info
from .capture_artifact import read
from .photo_index import thumbnail


def _pixels(data, size):
    info = image_info(data)
    if info['format'] != 'png' or (info['width'], info['height']) != size:
        raise ValueError('Mismatched original or mask resolution')
    if data[25] not in (0, 2):
        raise ValueError('Use opaque RGB or greyscale originals and masks')
    w, h = size
    scale = next((i for i in range(32, 0, -1)
                  if min(w, h) >= 90 * i and not (w % i or h % i)), 1)
    if not 48 <= min(w, h) or w * h > 500_000 * scale ** 2:
        raise ValueError('No bounded assessment grid at this aspect ratio')
    return w // scale, h // scale, thumbnail(data, w // scale, h // scale)


def _sample(data, mask, size):
    w, h, pixels = _pixels(data, size)
    stencil = _pixels(mask, size)[2]
    if any(value not in (0, 255) for value in stencil) or not (
            stencil[::3] == stencil[1::3] == stencil[2::3]):
        raise ValueError('Need a black and white silhouette')
    actor = {i for i, v in enumerate(stencil[::3]) if v}
    if len(actor) < .025 * w * h or any(
            min(i % w, w - 1 - i % w, i // w, h - 1 - i // w) < 3 for i in actor):
        raise ValueError('Subject too small or touches the frame margin')
    luma = [(54*r + 183*g + 19*b) / 256 for r, g, b in
            zip(pixels[::3], pixels[1::3], pixels[2::3])]
    return w, h, actor, luma, pixels


def _frame(sample, background):
    w, h, actor, y, rgb = sample
    fg = sorted(y[i] for i in actor)
    spread = fg[int(.95 * len(fg))] - fg[int(.05 * len(fg))]
    clipping = mean(v <= 5 or v >= 250 for v in fg)
    contrast = abs(mean(fg) - mean(y[i] for i in background))
    chroma = mean(max(rgb[i*3:i*3+3]) - min(rgb[i*3:i*3+3]) for i in background)
    detail = [abs(y[i] - y[j]) for i in actor for j in (i-1, i-w) if j in actor]
    tiles = {}
    for i in background:
        if i-1 in background and i-w in background:
            key = (i % w * 8 // w, i // w * 6 // h)
            tiles.setdefault(key, []).append(max(abs(y[i]-y[i-1]), abs(y[i]-y[i-w])) > 22)
    if not tiles or not detail:
        raise ValueError('Insufficient subject or background neighbourhood')
    worst = max((mean(t) for t in tiles.values() if len(t) >= 12), default=1.)
    reasons = [name for name, reject in (
        ('clipping', clipping > .08), ('low-tonal-range', spread < 24),
        ('low-separation', contrast < 12), ('busy-backdrop', worst > .24),
        ('coloured-backdrop', chroma > 42), ('low-detail', mean(detail) < 1.5)) if reject]
    return dict(clipped=clipping, tonalRange=spread, contrast=contrast, chroma=chroma,
                detail=mean(detail), worstBusyTile=worst, reasons=reasons,
                score=contrast + spread/3 - worst*90 - clipping*100 - chroma/3)


def assess(before, after):
    """Input per frame is (original PNG bytes, reviewed silhouette PNG bytes)."""
    info = image_info(before[0])
    size = (info['width'], info['height'])
    if before[0] == after[0]:
        raise ValueError('Duplicate capture bytes')
    a, b = [_sample(*pair, size) for pair in (before, after)]
    w, h = a[:2]
    if a[4] == b[4]:
        raise ValueError('Identical sampled pixels')
    # The outline can change on either frame. Never score that area as clutter.
    excluded = {i + dy*w + dx for i in a[2] | b[2] for dy in range(-2, 3) for dx in range(-2, 3)}
    background = {i for i in range(w*h) if i not in excluded and i % w and i >= w}
    if len(background) < .25*w*h:
        raise ValueError('Insufficient common background')
    drift = mean(max(abs(a[4][i*3+c]-b[4][i*3+c]) for c in range(3)) > 16 for i in background)
    frames = [_frame(sample, background) for sample in (a, b)]
    reasons = sorted(set(frames[0]['reasons'] + frames[1]['reasons']))
    if drift > .015:
        reasons.append('moving-backdrop')
    return dict(grid=[w, h], frames=frames, drift=drift, reasons=reasons,
                score=min(frame['score'] for frame in frames)-100*drift)


def review_pair(path, group):
    """Use one verified original SE pair with two locally approved silhouette masks."""
    path = Path(path).absolute()
    proof = photo_archive.verify(path, group)
    if (proof['status'] != 'verified' or proof.get('terminalRunResult') != 'passed'
            or len(proof['photographs']) != 2):
        raise ValueError('Require one verified two-shot group in a passed run')
    inputs, bindings = [], []
    for shot in proof['photographs']:
        pin = shot['artifact']
        data = read(path / pin['file'], path / 'photography-artifacts')
        digest = sha256(data).hexdigest()
        if digest != pin['sha256']:
            raise ValueError('Frame changed after verification')
        masks = path.parent.parent / 'review-masks'
        mask = read(masks / (digest + '.png'), masks)
        bindings.append(dict(photoId=shot['photoId'], original=digest, mask=sha256(mask).hexdigest()))
        inputs.append((data, mask))
    return dict(run=proof['runId'], group=group, bindings=bindings, **assess(*inputs))


def select_pair(candidates):
    rows, refused = [], []
    for path, group in candidates:
        try:
            rows.append(review_pair(path, group))
        except (ValueError, OSError) as exc:
            refused.append(dict(path=str(path), group=group, reason=str(exc)))
    choices = [row for row in rows if not row['reasons']]
    best = min(choices, key=lambda r: (-r['score'], r['run'], r['group']), default=None)
    return dict(selected=best, evaluated=rows, unavailable=refused, requiresVisualReview=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pair', nargs=2, action='append', metavar=('RUN_DIR', 'GROUP'), required=True)
    report = select_pair(parser.parse_args().pair)
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report['selected'] else 2)
