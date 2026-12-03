"""Screen fixed reference speeds against the verified six-signal observation window."""
import argparse
from bisect import bisect_right
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
import gzip
from itertools import product
from math import ceil
from pathlib import Path
import hashlib
import importlib.util
import json
from _mapo_spat import KST, sample_digest

spec = importlib.util.spec_from_file_location('audit', Path(__file__).with_name('audit-mapo-spat-shared-windows.py'))
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

STEP = 0.05
MIN_CLEARANCE = 0.65
MIN_GREEN_BEFORE = 0.8
MIN_GREEN_AFTER = 1.0
MIN_FINISH = 15
BUMPER_OFFSET = 2.42


def load_json(path):
    open_text = gzip.open if path.suffix == '.gz' else open
    with open_text(path, 'rt', encoding='utf-8') as stream:
        return json.load(stream)


def kst(epoch, elapsed):
    return datetime.fromtimestamp((epoch + round(elapsed * 1000)) / 1000, KST).isoformat(timespec='milliseconds')


def load_inputs(args):
    coverage, source, controlled, route, geometry = (
        load_json(path) for path in (args.coverage, args.source, args.controlled, args.route, args.geometry)
    )
    if not controlled['passed'] or not controlled['fixture_sha256'] == route['fixture_sha256'] == coverage['fixture_sha256']:
        raise ValueError('Use a passed control run from the audited route and fixture.')
    if sample_digest(args.sample) != coverage['sample_sha256']:
        raise ValueError('The sample does not match the verified observation audit.')
    fields = {a['site']: a['field'] for a in coverage['approaches']}
    records, _, _, _ = audit.read_states(args.sample, fields, source)
    gap_limit = coverage['maximum_sample_gap_ms']
    runs = audit.shared_runs([audit.observed_runs(records[site], gap_limit) for site in fields])
    if not runs:
        raise ValueError('The selected directions have no continuous common window.')
    if args.window_kst is None:
        first, last = max(runs, key=lambda pair: pair[1] - pair[0])
    else:
        bounds = [datetime.fromisoformat(value) for value in args.window_kst]
        if any(bound.utcoffset() != KST.utcoffset(None) for bound in bounds):
            raise ValueError('Use ISO-8601 timestamps with the explicit +09:00 KST offset.')
        first, last = [round(bound.timestamp() * 1000) for bound in bounds]
        if not any(start <= first < last <= end for start, end in runs):
            raise ValueError('The selected window is outside continuous observed coverage.')
    start_progress = controlled['samples'][0]['planned_lane_occupancy']['progress_m']
    stops = []
    native_plan = []
    for stop in controlled['stops']:
        site = stop['public_id']
        # Bumper-to-line is measured by the native stop waypoint and CARLA vehicle bounding box.
        hold = stop['red_hold']
        progress = hold['planned_lane_occupancy']['progress_m'] + hold['bumper_distance_m'] - start_progress
        readings = sorted(records[site].items())
        left = max(i for i, (t, _) in enumerate(readings) if t <= first)
        right = min(i for i, (t, _) in enumerate(readings) if t >= last)
        readings = readings[left:right + 1]
        if any(color not in ('Red', 'Yellow', 'Green') for _, color in readings):
            raise ValueError(f'The common window contains an unsupported signal reading at {site}.')
        max_gap = max(b[0] - a[0] for a, b in zip(readings, readings[1:]))
        if max_gap > gap_limit:
            raise ValueError(f'The common window crosses an observation gap at {site}.')
        changes = [(float('-inf'), float('-inf'), readings[0][1])]
        green = []
        green_start = readings[0][0] if readings[0][1] == 'Green' else None
        for (before, old), (after, new) in zip(readings, readings[1:]):
            if old == new:
                continue
            changes.append(((before - first) / 1000, (after - first) / 1000, new))
            if old == 'Green':
                green.append(((max(green_start, first) - first) / 1000, (min(before, last) - first) / 1000))
            green_start = after if new == 'Green' else None
        if green_start is not None:
            green.append(((max(green_start, first) - first) / 1000, (last - first) / 1000))
        stops.append((site, progress, tuple(changes), tuple(green)))
        native_plan.append({'junction': site, 'native_front_crossing_progress_m': round(progress, 3),
                            'max_observation_gap_ms': max_gap, 'confirmed_green_intervals_s': green})
    goal = controlled['route_exit']['planned_lane_occupancy']['progress_m'] - start_progress
    return first, last, stops, goal, native_plan, coverage, geometry


def signal_timeline(start, changes, transition_mode):
    if transition_mode == 'latest':
        # A first observed new color starts on the next fixed simulation tick.
        effective = [start + ceil((hi - start) / STEP - 1e-8) * STEP if hi != float('-inf') else hi for _, hi, _ in changes]
    else:
        effective = [start + ceil((lo - start + 0.001) / STEP - 1e-8) * STEP if lo != float('-inf') else lo for lo, _, _ in changes]
    return effective, [color for _, _, color in changes]


def simulate(stops, goal, departure, cruise, duration, red_lookahead, parameters):
    accel, brake, scale, lookahead, delay_ticks, timing = parameters
    t, x, v = departure, 0., 0.
    speed = cruise / 3.6 * scale
    idx, brake_ticks, latched, clearance = 0, 0, False, None
    crossings = []
    native = [signal_timeline(departure, changes, timing) for _, _, changes, _ in stops]
    while t < duration - MIN_FINISH:
        if idx < len(stops):
            site, line, _, green = stops[idx]
            phase_times, colors = native[idx]
            color = colors[bisect_right(phase_times, t + 1e-7) - 1]
            distance = line - x
            if color == 'Red' and (latched or distance <= red_lookahead + v - BUMPER_OFFSET + lookahead):
                latched = True
                brake_ticks += 1
            else:
                latched = False
                brake_ticks = 0
            braking = brake_ticks > delay_ticks
            if braking and v < 0.02:
                clearance = distance if clearance is None else min(clearance, distance)
                if clearance < MIN_CLEARANCE:
                    return None
        else:
            braking = False
        new_speed = max(0., v - brake * STEP) if braking else min(speed, v + accel * STEP)
        advance = (v + new_speed) * .5 * STEP
        if idx < len(stops) and x + advance >= line:
            crossed = t + STEP * (line - x) / advance
            confirmed = next(((a, b) for a, b in green if a + MIN_GREEN_BEFORE <= crossed <= b - MIN_GREEN_AFTER), None)
            if not confirmed:
                return None
            a, b = confirmed
            crossings.append((site, crossed, crossed - a, b - crossed, clearance))
            idx, brake_ticks, latched, clearance = idx + 1, 0, False, None
        if x + advance >= goal:
            return (t + STEP * (goal - x) / advance, crossings) if idx == len(stops) else None
        x, v, t = x + advance, new_speed, t + STEP
    return None


def scan_cruise(job):
    stops, goal, departures, cruise, horizon, red_lookahead = job
    nominal = (2.5, 2.85, 0.985, 0., 1, 'latest')
    candidates = []
    for departure in departures:
        simulated = simulate(stops, goal, departure, cruise, horizon, red_lookahead, nominal)
        if simulated:
            finish, crossings = simulated
            candidates.append((departure, cruise, finish, crossings))
    return candidates


def submit(args):
    first, last, stops, goal, native, coverage, geometry = load_inputs(args)
    duration = (last - first) / 1000
    departures = [(t - first) / 1000 for t in range(ceil(first / 1000) * 1000, first + 62001, 1000)]
    cruises = args.target_speeds_kph
    jobs = [(stops, goal, departures, cruise, duration, args.reference_red_lookahead_m) for cruise in cruises]
    with ProcessPoolExecutor(4) as pool:
        candidates = [candidate for result in pool.map(scan_cruise, jobs) for candidate in result]
    candidates.sort(key=lambda c: min(min(d[2], d[3]) for d in c[3]), reverse=True)
    print(f'{len(candidates)} nominal combinations passed.', flush=True)
    # Extremes favor early/late arrival, weak/strong brake, delayed actor application and observation brackets.
    envelope = list(product((1.5, 4.2), (2.6, 3.1), (.975, 1.025), (-.25, .25), (1, 2), ('earliest', 'latest')))
    accepted = []
    for departure, cruise, nominal_finish, nominal_crossings in candidates:
        trials = []
        for parameters in envelope:
            trial = simulate(stops, goal, departure, cruise, duration, args.reference_red_lookahead_m, parameters)
            if not trial or not any(p[4] is not None for p in trial[1]):
                break
            trials.append(trial)
        if len(trials) != len(envelope):
            continue
        crossings = []
        for stop, nominal in enumerate(nominal_crossings):
            all_trials = [values[stop] for _, values in trials]
            clearances = [phase[4] for phase in all_trials if phase[4] is not None]
            crossings.append({'junction': nominal[0], 'nominal_passage_kst': kst(first, nominal[1]),
                              'earliest_passage_kst': kst(first, min(phase[1] for phase in all_trials)),
                              'latest_passage_kst': kst(first, max(phase[1] for phase in all_trials)),
                              'minimum_after_first_green_observation_s': round(min(phase[2] for phase in all_trials), 3),
                              'minimum_before_last_green_observation_s': round(min(phase[3] for phase in all_trials), 3),
                              'red_hold_scenarios': len(clearances),
                              'minimum_red_hold_clearance_m': round(min(clearances), 3) if clearances else None})
        latest_finish = max(finish for finish, _ in trials)
        result = {'departure_source_offset_s': round(departure, 3), 'departure_kst': kst(first, departure),
                  'target_speed_kph': cruise, 'nominal_finish_kst': kst(first, nominal_finish),
                  'worst_finish_kst': kst(first, latest_finish), 'nominal_motion_time_s': round(nominal_finish-departure, 3),
                  'worst_motion_time_s': round(latest_finish-departure, 3), 'source_end_margin_s': round(duration-latest_finish, 3),
                  'crossings': crossings}
        accepted.append(result)
    accepted.sort(key=lambda row: (min(s['minimum_before_last_green_observation_s'] for s in row['crossings']), -row['target_speed_kph']), reverse=True)
    print(f'{len(accepted)} combinations passed all {len(envelope)} stress variants.', flush=True)
    args.output.write_text(json.dumps({'scope': 'Offline one-dimensional reactive screen with native stop progress. Native lateral dynamics and completion require a physical replay.',
       'window_start_kst': kst(first, 0), 'window_end_kst': kst(first, duration), 'window_duration_s': duration,
       'route_length_m': round(goal, 3), 'sample_sha256': coverage['sample_sha256'], 'archive': coverage['archive_source'],
       'fixture_sha256': coverage['fixture_sha256'], 'baseline_sha256': hashlib.file_digest(args.controlled.open('rb'), 'sha256').hexdigest(),
       'geometry': geometry, 'historical_body_crossing_geometry': native, 'tested_target_speeds_kph': cruises,
       'simulator_test_speed_ceiling_kph': 30, 'base_reference_red_lookahead_m': args.reference_red_lookahead_m, 'departure_grid_windows': len(departures), 'results_nominal': len(candidates),
       'stress_envelope': {'variants_count': len(envelope), 'drive_acceleration_mps2': [1.5, 4.2], 'brake_deceleration_mps2': [2.6, 3.1],
           'cruise_scale': [.975, 1.025], 'lookahead_delta_m': [-.25, .25], 'braking_latency_s': [STEP, 2 * STEP],
           'phase_timing': ['as soon as the preceding observation permits', 'at first observed changed phase'],
           'minimum_hold_clearance_m': MIN_CLEARANCE, 'minimum_green_open_s': MIN_GREEN_BEFORE,
           'minimum_green_remaining_s': MIN_GREEN_AFTER, 'minimum_time_before_coverage_end_s': MIN_FINISH},
       'stress_qualified_count': len(accepted), 'strongest_candidates': accepted[:8]}, indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('sample', 'coverage', 'source', 'route', 'controlled', 'geometry', 'output'):
        parser.add_argument(f'--{name}', type=Path, required=True)
    parser.add_argument('--window-kst', nargs=2, metavar=('START', 'END'),
                        help='Limit the search to a fully observed common window, with explicit +09:00 offset.')
    parser.add_argument('--target-speeds-kph', type=float, nargs='+', default=list(range(18, 28)),
                        help='Nominal reference speeds to compare below the 30 km/h test ceiling.')
    parser.add_argument('--reference-red-lookahead-m', type=float, default=5.)
    args = parser.parse_args()
    if not 0. < args.reference_red_lookahead_m <= 30.:
        parser.error('Choose a positive base signal detection range no greater than 30 meters.')
    if any(not 0. < speed < 30. for speed in args.target_speeds_kph):
        parser.error('Choose positive reference speeds below the 30 km/h test ceiling.')
    submit(args)
