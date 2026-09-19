class SDNController:
    """Domain-local VNF directory and logical service-chain forwarding plans.

    Pass a LinkManager directly, or a Scenario containing exactly one manager.
    A flow requests ordered (preferred_vsg_id, vnf_type) pairs. Alternatives
    preserve type and stage order, preferring the requested VSG when reachable.
    """

    def __init__(self, scenario=None, *, link_manager=None):
        self.scenario = scenario
        if link_manager is None and scenario is not None:
            link_manager = getattr(scenario, "link_manager", None)
            if link_manager is None:
                managers = list(scenario.managers.values())
                if len(managers) == 1:
                    link_manager = managers[0].link_manager
        if link_manager is None:
            raise ValueError("provide link_manager explicitly for zero/multiple managers")
        self.link_manager = link_manager
        self.vsgs = {}
        self.vnf_locations = {}
        self.flow_requests = {}
        self.flow_rules = {}
        self.flow_rule_update_count = 0
        self.resolution_update_count = 0

    def register_vsg(self, vsg):
        self.vsgs[vsg.id] = vsg
        vsg.publish_resolution_table(self.vnf_locations)

    def on_vnf_location_changed(self, *, vsg_id, vnf_type, old_host, new_host):
        key = (vsg_id, vnf_type)
        if new_host is None:
            self.vnf_locations.pop(key, None)
        else:
            self.vnf_locations[key] = new_host
        self.resolution_update_count += 1
        for vsg in self.vsgs.values():
            vsg.publish_resolution_table(self.vnf_locations)
        self.refresh_flows()

    def resolve_vnf(self, vsg_id, vnf_type):
        return self.vnf_locations.get((vsg_id, vnf_type))

    def compute_route(self, source, destination):
        if source == destination:
            return [source]
        route = self.link_manager.route(source, destination)
        if route is None:
            raise RuntimeError(f"No physical route: {source} -> {destination}")
        return route

    def install_flow(self, flow_id, vnf_sequence):
        sequence = [tuple(key) for key in vnf_sequence]
        if not sequence or any(len(key) != 2 for key in sequence):
            raise ValueError("vnf_sequence must contain (vsg_id, vnf_type) pairs")
        self.flow_requests[flow_id] = sequence
        self._rebuild_flow(flow_id)
        return self.flow_rules[flow_id]

    def _rebuild_flow(self, flow_id):
        requested = self.flow_requests[flow_id]
        candidates = []
        for preferred in requested:
            keys = sorted(
                (key for key in self.vnf_locations if key[1] == preferred[1]),
                key=repr,
            )
            if preferred in keys:
                keys.remove(preferred)
                keys.insert(0, preferred)
            candidates.append(keys)

        def search(stage, chosen, hosts, segments):
            if stage == len(candidates):
                return chosen, hosts, segments
            for key in candidates[stage]:
                host = self.vnf_locations[key]
                routes = segments
                if hosts:
                    try:
                        route = self.compute_route(hosts[-1], host)
                    except RuntimeError:
                        continue
                    routes = segments + [route]
                result = search(stage + 1, chosen + [key], hosts + [host], routes)
                if result is not None:
                    return result
            return None

        result = search(0, [], [], [])
        if result is None:
            rule = {
                "status": "blocked", "requested_vnfs": list(requested),
                "vnfs": [], "hosts": [], "segments": [], "forwarding": [],
            }
        else:
            vnfs, hosts, segments = result
            rule = {
                "status": "active", "requested_vnfs": list(requested),
                "vnfs": vnfs, "hosts": hosts, "segments": segments,
                "forwarding": [
                    {"chain_stage": stage, "vnf": key,
                     "egress_port": vnfs[stage + 1] if stage + 1 < len(vnfs) else None}
                    for stage, key in enumerate(vnfs)
                ],
            }
        if self.flow_rules.get(flow_id) != rule:
            self.flow_rules[flow_id] = rule
            self.flow_rule_update_count += 1

    def refresh_flows(self):
        """Reconcile retained requests after VNF or physical topology updates."""
        for flow_id in self.flow_requests:
            self._rebuild_flow(flow_id)

    def invalidate_routes_for_vnf(self, vsg_id, vnf_type):
        # Preserve requests and rebuild, including chains currently using a backup.
        self.refresh_flows()
