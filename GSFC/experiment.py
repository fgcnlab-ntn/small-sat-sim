"""Configuration-driven runner: python -m GSFC.experiment --all."""
from __future__ import annotations
import argparse
import csv
import json
import logging
from pathlib import Path
from typing import Any
from .models import Flow, Satellite
from .movement import CSVMovement
from .sdn import SDNController
from .simulation import Simulation
from .vsg import VSG

DEFAULT_CONFIG = Path(__file__).with_name('experiment_config.json')


def build_experiment(name: str, config_path: str | Path = DEFAULT_CONFIG) -> Simulation:
    """Create an isolated run from a base configuration and a named override."""
    config_path = Path(config_path)
    config = json.loads(config_path.read_text(encoding='utf-8'))
    if name not in config['experiments']:
        raise ValueError(f'Unknown experiment: {name}')
    settings = config['simulation'] | config['experiments'][name].get('simulation', {})
    variant = config['experiments'][name]
    satellite_specs = config['satellites'] + variant.get('additional_satellites', [])
    satellites: dict[str, Satellite] = {}
    for spec in satellite_specs:
        if spec['sat_id'] in satellites:
            raise ValueError('Duplicate satellite configuration')
        capacity = variant.get('capacity_overrides', {}).get(spec['sat_id'], spec.get('vnf_capacity', 1))
        satellite = Satellite(spec['sat_id'], capacity)
        for vnf in spec.get('vnfs', []):
            satellite.deploy_vnf(vnf)
        satellites[satellite.sat_id] = satellite
    unknown_overrides = set(variant.get('capacity_overrides', {})) - satellites.keys()
    if unknown_overrides:
        raise ValueError(f'Unknown capacity overrides: {unknown_overrides}')
    controller = SDNController()
    for spec in config['vsgs'] + variant.get('additional_vsgs', []):
        controller.add_vsg(VSG(spec['vsg_id'], spec.get('required_vnfs', [])))
    for src, dst, weight in config['links'] + variant.get('additional_links', []):
        controller.add_link(src, dst, weight)
    movement = CSVMovement.from_csv(config_path.parent / variant.get('movement_csv', config['movement_csv']),
                                    satellites, controller.vsgs, settings['step'])
    flows = [Flow(**spec) for spec in config['flows']]
    return Simulation(satellites, controller, movement, flows=flows, **settings)


def run_experiments(names: list[str], output: str | Path,
                    config_path: str | Path = DEFAULT_CONFIG) -> list[dict[str, Any]]:
    """Run and export independent scenarios plus a comparison CSV."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for name in names:
        sim = build_experiment(name, config_path)
        directory = output / name
        directory.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(directory / 'simulation.log', mode='w', encoding='utf-8')
        logger = sim.events.logger
        previous_level = logger.level
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
        try:
            result = sim.run()
            result.export(directory, sim.nfvo.deployments)
            rows.append({'experiment': name, **result.metrics()})
        finally:
            logger.removeHandler(handler)
            logger.setLevel(previous_level)
            handler.close()
    with (output / 'comparison.csv').open('w', newline='', encoding='utf-8') as stream:
        fields = ['experiment', 'total_vnf_deployments', 'proactive_vnf_deployments',
                  'reactive_vnf_deployments', 'failed_vnf_deployments', 'nfvo_to_sdn_notifications',
                  'sdn_reroutes', 'service_interruptions', 'total_service_interruption_time',
                  'flow_interruptions', 'total_flow_interruption_time', 'flow_path_changes']
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--all', action='store_true', help='Run every configured experiment')
    choice.add_argument('--experiment', default='A', help='Configured experiment name')
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    parser.add_argument('--output', type=Path, default=Path('output/gsfc'))
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format='%(message)s')
    for handler in logging.getLogger().handlers:
        handler.setLevel(logging.INFO if args.verbose else logging.WARNING)
    names = list(json.loads(args.config.read_text(encoding='utf-8'))['experiments']) if args.all else [args.experiment]
    rows = run_experiments(names, args.output, args.config)
    print(json.dumps(rows, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
