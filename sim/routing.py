from heapq import heappop, heappush
from itertools import count

from typing import TYPE_CHECKING
import abc
import networkx as nx
import random

if TYPE_CHECKING:
    from link import LinkManager


class RoutingPolicy(metaclass=abc.ABCMeta):
    def __init__(self) -> None:
        pass

    @abc.abstractmethod
    def update(self, link_manager: "LinkManager"):
        return NotImplemented


class DijkstraRoutingPolicy(RoutingPolicy):
    """Distance routes; nodes marked endpoint_only may originate/receive only."""

    def __init__(self) -> None:
        super().__init__()

    def update(self, link_manager: "LinkManager"):
        G = link_manager.satellites_graph
        if link_manager.update_flag or link_manager.routing_table is None:
            endpoints = {node for node, data in G.nodes(data=True)
                         if data.get("endpoint_only", False)}
            if endpoints:
                table = {}
                for source in G:
                    # An endpoint can originate traffic and receive traffic,
                    # but cannot forward traffic originating at another node.
                    view = nx.subgraph_view(
                        G, filter_edge=lambda u, v, source=source:
                        u == source or u not in endpoints)
                    table[source] = nx.single_source_dijkstra(view, source, weight="weight")
                link_manager.routing_table = table
            else:
                link_manager.routing_table = dict(nx.all_pairs_dijkstra(G, weight="weight"))
            link_manager.reset_update_flag()


class StableRouteLocalRoutingPolicy(RoutingPolicy):
    def __init__(self) -> None:
        super().__init__()

    def _weight_function(self, G, weight):
        """**Modified from NetworkX**
        Returns a function that returns the weight of an edge.

        The returned function is specifically suitable for input to
        functions :func:`_dijkstra` and :func:`_bellman_ford_relaxation`.

        Parameters
        ----------
        G : NetworkX graph.

        weight : string or function
            If it is callable, `weight` itself is returned. If it is a string,
            it is assumed to be the name of the edge attribute that represents
            the weight of an edge. In that case, a function is returned that
            gets the edge weight according to the specified edge attribute.

        Returns
        -------
        function
            This function returns a callable that accepts exactly three inputs:
            a node, an node adjacent to the first one, and the edge attribute
            dictionary for the eedge joining those nodes. That function returns
            a number representing the weight of an edge.

        If `G` is a multigraph, and `weight` is not callable, the
        minimum edge weight over all parallel edges is returned. If any edge
        does not have an attribute with key `weight`, it is assumed to
        have weight one.

        """
        if callable(weight):
            return weight
        # If the weight keyword argument is not callable, we assume it is a
        # string representing the edge attribute containing the weight of
        # the edge.
        if G.is_multigraph():
            return lambda u, v, d: min(attr.get(weight, 1) for attr in d.values())
        return lambda u, v, data: data.get(weight, 1)

    def _dijkstra_multisource(self, G, sources, weight, pred=None, paths=None, cutoff=None, target=None, nhop=None):
        """**Modified from NetworkX**
        Uses Dijkstra's algorithm to find shortest weighted paths

        Parameters
        ----------
        G : NetworkX graph

        sources : non-empty iterable of nodes
            Starting nodes for paths. If this is just an iterable containing
            a single node, then all paths computed by this function will
            start from that node. If there are two or more nodes in this
            iterable, the computed paths may begin from any one of the start
            nodes.

        weight: function
            Function with (u, v, data) input that returns that edges weight

        pred: dict of lists, optional(default=None)
            dict to store a list of predecessors keyed by that node
            If None, predecessors are not stored.

        paths: dict, optional (default=None)
            dict to store the path list from source to each node, keyed by node.
            If None, paths are not stored.

        target : node label, optional
            Ending node for path. Search is halted when target is found.

        cutoff : integer or float, optional
            Length (sum of edge weights) at which the search is stopped.
            If cutoff is provided, only return paths with summed weight <= cutoff.

        Returns
        -------
        distance : dictionary
            A mapping from node to shortest distance to that node from one
            of the source nodes.

        Raises
        ------
        NodeNotFound
            If any of `sources` is not in `G`.

        Notes
        -----
        The optional predecessor and path dictionaries can be accessed by
        the caller through the original pred and paths objects passed
        as arguments. No need to explicitly return pred or paths.

        """
        G_succ = G._succ if G.is_directed() else G._adj

        push = heappush
        pop = heappop
        dist = {}  # dictionary of final distances
        seen = {}
        # fringe is heapq with 3-tuples (distance,c,node)
        # use the count c to avoid comparing nodes (may not be able to)
        c = count()
        fringe = []
        for source in sources:
            if nhop is not None:
                nhop[source] = {source}
            seen[source] = 0
            push(fringe, (0, next(c), source))
        while fringe:
            d, _, v = pop(fringe)
            if v in dist:
                continue  # already searched this node.
            dist[v] = d
            if v == target:
                break
            for u, e in G_succ[v].items():
                cost = weight(v, u, e)
                if cost is None:
                    continue
                vu_dist = dist[v] + cost
                if cutoff is not None:
                    if vu_dist > cutoff:
                        continue
                if u in dist:
                    u_dist = dist[u]
                    if vu_dist < u_dist:
                        raise ValueError("Contradictory paths found:", "negative weights?")
                    elif vu_dist == u_dist:
                        if pred is not None:
                            pred[u].append(v)
                        if nhop is not None:
                            nhop[u] |= nhop[v]
                elif u not in seen or vu_dist < seen[u]:
                    seen[u] = vu_dist
                    push(fringe, (vu_dist, next(c), u))
                    if paths is not None:
                        paths[u] = paths[v] + [u]
                    if pred is not None:
                        pred[u] = [v]
                    if nhop is not None:
                        nhop[u] = set()
                        if v in sources:
                            nhop[u] = {u}
                        else:
                            nhop[u] |= nhop[v]
                elif vu_dist == seen[u]:
                    if pred is not None:
                        pred[u].append(v)
                    if nhop is not None:
                        if v in sources:
                            nhop[u] = {u}
                        else:
                            nhop[u] |= nhop[v]

        # The optional predecessor and path dictionaries can be accessed
        # by the caller via the pred and paths objects passed as arguments.
        return dist

    def multi_source_dijkstra(self, G, sources, target=None, cutoff=None, weight="weight", nhop=None):
        """**Modified from NetworkX**
        Find shortest weighted paths and lengths from a given set of
        source nodes.

        Uses Dijkstra's algorithm to compute the shortest paths and lengths
        between one of the source nodes and the given `target`, or all other
        reachable nodes if not specified, for a weighted graph.

        Parameters
        ----------
        G : NetworkX graph

        sources : non-empty set of nodes
            Starting nodes for paths. If this is just a set containing a
            single node, then all paths computed by this function will start
            from that node. If there are two or more nodes in the set, the
            computed paths may begin from any one of the start nodes.

        target : node label, optional
            Ending node for path

        cutoff : integer or float, optional
            Length (sum of edge weights) at which the search is stopped.
            If cutoff is provided, only return paths with summed weight <= cutoff.

        weight : string or function
            If this is a string, then edge weights will be accessed via the
            edge attribute with this key (that is, the weight of the edge
            joining `u` to `v` will be ``G.edges[u, v][weight]``). If no
            such edge attribute exists, the weight of the edge is assumed to
            be one.

            If this is a function, the weight of an edge is the value
            returned by the function. The function must accept exactly three
            positional arguments: the two endpoints of an edge and the
            dictionary of edge attributes for that edge. The function must
            return a number.

        Returns
        -------
        distance, path : pair of dictionaries, or numeric and list
            If target is None, returns a tuple of two dictionaries keyed by node.
            The first dictionary stores distance from one of the source nodes.
            The second stores the path from one of the sources to that node.
            If target is not None, returns a tuple of (distance, path) where
            distance is the distance from source to target and path is a list
            representing the path from source to target.

        Notes
        -----
        Edge weight attributes must be numerical.
        Distances are calculated as sums of weighted edges traversed.

        The weight function can be used to hide edges by returning None.
        So ``weight = lambda u, v, d: 1 if d['color']=="red" else None``
        will find the shortest red path.

        Based on the Python cookbook recipe (119466) at
        https://code.activestate.com/recipes/119466/

        This algorithm is not guaranteed to work if edge weights
        are negative or are floating point numbers
        (overflows and roundoff errors can cause problems).

        Raises
        ------
        ValueError
            If `sources` is empty.
        NodeNotFound
            If any of `sources` is not in `G`.

        See Also
        --------
        multi_source_dijkstra_path
        multi_source_dijkstra_path_length

        """
        if not sources:
            raise ValueError("sources must not be empty")
        for s in sources:
            if s not in G:
                raise nx.NodeNotFound(f"Node {s} not found in graph")
        if target in sources:
            return (0, [target])
        weight = self._weight_function(G, weight)
        paths = {source: [source] for source in sources}  # dictionary of paths
        dist = self._dijkstra_multisource(G, sources, weight, paths=paths, cutoff=cutoff, target=target, nhop=nhop)
        if target is None:
            return (dist, paths)
        try:
            return (dist[target], paths[target])
        except KeyError as err:
            raise nx.NetworkXNoPath(f"No path to {target}.") from err

    def single_source_dijkstra(self, G, source, target=None, cutoff=None, weight="weight", nhop=None):
        """**Modified from NetworkX**
        Find shortest weighted paths and lengths from a source node.

        Compute the shortest path length between source and all other
        reachable nodes for a weighted graph.

        Uses Dijkstra's algorithm to compute shortest paths and lengths
        between a source and all other reachable nodes in a weighted graph.

        Parameters
        ----------
        G : NetworkX graph

        source : node label
            Starting node for path

        target : node label, optional
            Ending node for path

        cutoff : integer or float, optional
            Length (sum of edge weights) at which the search is stopped.
            If cutoff is provided, only return paths with summed weight <= cutoff.


        weight : string or function
            If this is a string, then edge weights will be accessed via the
            edge attribute with this key (that is, the weight of the edge
            joining `u` to `v` will be ``G.edges[u, v][weight]``). If no
            such edge attribute exists, the weight of the edge is assumed to
            be one.

            If this is a function, the weight of an edge is the value
            returned by the function. The function must accept exactly three
            positional arguments: the two endpoints of an edge and the
            dictionary of edge attributes for that edge. The function must
            return a number.

        Returns
        -------
        distance, path : pair of dictionaries, or numeric and list.
            If target is None, paths and lengths to all nodes are computed.
            The return value is a tuple of two dictionaries keyed by target nodes.
            The first dictionary stores distance to each target node.
            The second stores the path to each target node.
            If target is not None, returns a tuple (distance, path), where
            distance is the distance from source to target and path is a list
            representing the path from source to target.

        Raises
        ------
        NodeNotFound
            If `source` is not in `G`.

        Notes
        -----
        Edge weight attributes must be numerical.
        Distances are calculated as sums of weighted edges traversed.

        The weight function can be used to hide edges by returning None.
        So ``weight = lambda u, v, d: 1 if d['color']=="red" else None``
        will find the shortest red path.

        Based on the Python cookbook recipe (119466) at
        https://code.activestate.com/recipes/119466/

        This algorithm is not guaranteed to work if edge weights
        are negative or are floating point numbers
        (overflows and roundoff errors can cause problems).

        See Also
        --------
        single_source_dijkstra_path
        single_source_dijkstra_path_length
        single_source_bellman_ford
        """
        return self.multi_source_dijkstra(G, {source}, cutoff=cutoff, target=target, weight=weight, nhop=nhop)

    def all_pairs_dijkstra(self, G, cutoff=None, weight="weight"):
        """**Modified from NetworkX**
        Find shortest weighted paths and lengths between all nodes.

        Parameters
        ----------
        G : NetworkX graph

        cutoff : integer or float, optional
            Length (sum of edge weights) at which the search is stopped.
            If cutoff is provided, only return paths with summed weight <= cutoff.

        weight : string or function
            If this is a string, then edge weights will be accessed via the
            edge attribute with this key (that is, the weight of the edge
            joining `u` to `v` will be ``G.edge[u][v][weight]``). If no
            such edge attribute exists, the weight of the edge is assumed to
            be one.

            If this is a function, the weight of an edge is the value
            returned by the function. The function must accept exactly three
            positional arguments: the two endpoints of an edge and the
            dictionary of edge attributes for that edge. The function must
            return a number.

        Yields
        ------
        (node, (distance, path)) : (node obj, (dict, dict))
            Each source node has two associated dicts. The first holds distance
            keyed by target and the second holds paths keyed by target.
            (See single_source_dijkstra for the source/target node terminology.)
            If desired you can apply `dict()` to this function to create a dict
            keyed by source node to the two dicts.
        -----
        Edge weight attributes must be numerical.
        Distances are calculated as sums of weighted edges traversed.

        The yielded dicts only have keys for reachable nodes.
        """
        for n in G:
            nhop = dict()
            dist, path = self.single_source_dijkstra(G, n, cutoff=cutoff, weight=weight, nhop=nhop)
            yield (n, (dist, path, nhop))

    def update(self, link_manager: "LinkManager"):
        G = link_manager.satellites_graph

        if link_manager.update_flag or link_manager.routing_table is None:
            old_routing_table = link_manager.routing_table
            new_routing_table = dict(self.all_pairs_dijkstra(G, weight=lambda u, v, data: 1))

            for n in G:
                for m in G:
                    if n == m:
                        continue

                    if (
                        old_routing_table is not None
                        and n in old_routing_table
                        and m in old_routing_table[n][2]
                        and m in new_routing_table[n][2]
                    ):
                        if old_routing_table[n][2][m] in new_routing_table[n][2][m]:
                            new_routing_table[n][2][m] = old_routing_table[n][2][m]
                        else:
                            new_routing_table[n][2][m] = random.choice(tuple(new_routing_table[n][2][m]))
                    elif m in new_routing_table[n][2]:
                        new_routing_table[n][2][m] = random.choice(tuple(new_routing_table[n][2][m]))

            for n in G:
                for m in G:
                    if n == m:
                        continue

                    def trace(src, dst, path):
                        if src == dst:
                            return 0

                        nhop = new_routing_table[src][2][dst]
                        path.append(nhop)
                        return trace(nhop, dst, path) + G.get_edge_data(src, nhop)["weight"]

                    if m in new_routing_table[n][2]:
                        path = [n]
                        dist = trace(n, m, path)
                        new_routing_table[n][0][m] = dist
                        new_routing_table[n][1][m] = path

            link_manager.routing_table = new_routing_table
            link_manager.reset_update_flag()
