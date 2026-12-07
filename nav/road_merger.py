"""
Road Segment Merger for ATLAS
Chains disconnected road segments into continuous paths

Place this file in GPS_Spatialite/ directory (same level as config.py, projection.py)
"""
from collections import defaultdict


def merge_road_segments(segments, tolerance_deg=0.0001):
    """
    Merge connected road segments into longer continuous paths.
    
    At low zoom, OSM roads appear as many short disconnected segments.
    This function chains segments that share endpoints into longer paths,
    dramatically improving render quality and reducing the "dotted line" effect.
    
    Args:
        segments: List of (road_type, coords) where coords is [(lat, lon), ...]
        tolerance_deg: Max distance in degrees to consider endpoints "connected"
                       0.0001 deg ≈ 11 meters at equator
    
    Returns:
        List of (road_type, merged_coords) with fewer, longer paths
    """
    if not segments:
        return []
    
    # Group by road type - we only merge within same type
    by_type = defaultdict(list)
    for road_type, coords in segments:
        if coords and len(coords) >= 2:
            by_type[road_type].append(list(coords))
    
    merged_results = []
    
    for road_type, all_coords in by_type.items():
        merged_paths = _chain_segments(all_coords, tolerance_deg)
        for path in merged_paths:
            if len(path) >= 2:
                merged_results.append((road_type, path))
    
    return merged_results


def _chain_segments(coord_lists, tolerance):
    """
    Chain segments that share endpoints into longer paths.
    Uses greedy forward/backward extension from each unused segment.
    """
    if not coord_lists:
        return []
    
    n_segments = len(coord_lists)
    used = [False] * n_segments
    
    # Build spatial index of endpoints for fast neighbor lookup
    # Grid cells are 2x tolerance to ensure we check adjacent cells
    grid_size = tolerance * 2
    
    def grid_key(lat, lon):
        return (int(lat / grid_size), int(lon / grid_size))
    
    def nearby_keys(lat, lon):
        """Return this cell and 8 neighbors."""
        base = grid_key(lat, lon)
        for dlat in (-1, 0, 1):
            for dlon in (-1, 0, 1):
                yield (base[0] + dlat, base[1] + dlon)
    
    # Index: grid_key -> list of (segment_idx, is_end_point)
    # is_end_point: False = segment's first coord, True = segment's last coord
    endpoint_index = defaultdict(list)
    
    for seg_idx, coords in enumerate(coord_lists):
        # Index start point
        start_lat, start_lon = coords[0]
        endpoint_index[grid_key(start_lat, start_lon)].append((seg_idx, False))
        
        # Index end point
        end_lat, end_lon = coords[-1]
        endpoint_index[grid_key(end_lat, end_lon)].append((seg_idx, True))
    
    def find_connection(lat, lon, exclude_seg):
        """
        Find an unused segment with an endpoint near (lat, lon).
        Returns (segment_idx, is_end_point) or (None, None).
        """
        tolerance_sq = tolerance ** 2
        
        for key in nearby_keys(lat, lon):
            for seg_idx, is_end in endpoint_index.get(key, []):
                if used[seg_idx] or seg_idx == exclude_seg:
                    continue
                
                # Get the actual endpoint coordinate
                coords = coord_lists[seg_idx]
                pt = coords[-1] if is_end else coords[0]
                
                # Check distance
                dist_sq = (pt[0] - lat) ** 2 + (pt[1] - lon) ** 2
                if dist_sq <= tolerance_sq:
                    return seg_idx, is_end
        
        return None, None
    
    # Build chains using greedy extension
    result_paths = []
    
    for start_seg in range(n_segments):
        if used[start_seg]:
            continue
        
        used[start_seg] = True
        current_path = list(coord_lists[start_seg])
        
        # === Extend FORWARD from end of current path ===
        extensions = 0
        max_extensions = n_segments  # Safety limit
        
        while extensions < max_extensions:
            end_lat, end_lon = current_path[-1]
            next_seg, connects_at_end = find_connection(end_lat, end_lon, -1)
            
            if next_seg is None:
                break
            
            used[next_seg] = True
            next_coords = coord_lists[next_seg]
            
            if connects_at_end:
                # Their END connects to our end → reverse and append
                # [our path] + [their path reversed, skip duplicate point]
                for i in range(len(next_coords) - 2, -1, -1):
                    current_path.append(next_coords[i])
            else:
                # Their START connects to our end → append normally
                # [our path] + [their path, skip first point]
                current_path.extend(next_coords[1:])
            
            extensions += 1
        
        # === Extend BACKWARD from start of current path ===
        extensions = 0
        
        while extensions < max_extensions:
            start_lat, start_lon = current_path[0]
            prev_seg, connects_at_end = find_connection(start_lat, start_lon, -1)
            
            if prev_seg is None:
                break
            
            used[prev_seg] = True
            prev_coords = coord_lists[prev_seg]
            
            if connects_at_end:
                # Their END connects to our start → prepend normally
                # [their path, skip last point] + [our path]
                current_path = prev_coords[:-1] + current_path
            else:
                # Their START connects to our start → reverse and prepend
                # [their path reversed, skip last point] + [our path]
                reversed_prev = list(reversed(prev_coords))
                current_path = reversed_prev[:-1] + current_path
            
            extensions += 1
        
        result_paths.append(current_path)
    
    return result_paths


def merge_with_stats(segments, tolerance_deg=0.0001):
    """
    Merge segments and return stats for debugging.
    
    Returns:
        (merged_segments, stats_dict)
    """
    original_count = len(segments)
    original_points = sum(len(coords) for _, coords in segments)
    
    merged = merge_road_segments(segments, tolerance_deg)
    
    merged_count = len(merged)
    merged_points = sum(len(coords) for _, coords in merged)
    
    stats = {
        'original_segments': original_count,
        'merged_segments': merged_count,
        'reduction_ratio': merged_count / original_count if original_count > 0 else 0,
        'original_points': original_points,
        'merged_points': merged_points,
    }
    
    return merged, stats
