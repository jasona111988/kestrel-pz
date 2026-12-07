"""
ATLAS Projection
Coordinate conversion between lat/lon and screen pixels
Uses Web Mercator projection (EPSG:3857)
"""

import math
from . import config


def meters_per_pixel(lat, zoom):
    """Calculate meters per pixel at given latitude and zoom level"""
    return 156543.03392 * math.cos(math.radians(lat)) / (2 ** zoom)


def lat_lon_to_pixel(lat, lon, center_lat, center_lon, zoom, screen_width=None, screen_height=None):
    """Convert lat/lon to screen pixel coordinates"""
    if screen_width is None:
        screen_width = config.SCREEN_WIDTH
    if screen_height is None:
        screen_height = config.SCREEN_HEIGHT
    
    # World size in pixels at this zoom level
    world_size = 256 * (2 ** zoom)
    
    # Convert center to pixel coordinates in world space
    center_x = (center_lon + 180) / 360 * world_size
    center_y = (1 - math.log(math.tan(math.radians(center_lat)) + 
                1 / math.cos(math.radians(center_lat))) / math.pi) / 2 * world_size
    
    # Convert point to pixel coordinates in world space
    point_x = (lon + 180) / 360 * world_size
    point_y = (1 - math.log(math.tan(math.radians(lat)) + 
               1 / math.cos(math.radians(lat))) / math.pi) / 2 * world_size
    
    # Calculate screen position relative to center
    pixel_x = screen_width / 2 + (point_x - center_x)
    pixel_y = screen_height / 2 + (point_y - center_y)
    
    return int(pixel_x), int(pixel_y)


def pixel_to_lat_lon(pixel_x, pixel_y, center_lat, center_lon, zoom, screen_width=None, screen_height=None):
    """Convert screen pixel coordinates to lat/lon"""
    if screen_width is None:
        screen_width = config.SCREEN_WIDTH
    if screen_height is None:
        screen_height = config.SCREEN_HEIGHT
    
    world_size = 256 * (2 ** zoom)
    
    # Convert center to world pixel coordinates
    center_world_x = (center_lon + 180) / 360 * world_size
    center_world_y = (1 - math.log(math.tan(math.radians(center_lat)) + 
                1 / math.cos(math.radians(center_lat))) / math.pi) / 2 * world_size
    
    # Calculate world pixel coordinates from screen position
    world_x = center_world_x + (pixel_x - screen_width / 2)
    world_y = center_world_y + (pixel_y - screen_height / 2)
    
    # Convert back to lat/lon
    lon = world_x / world_size * 360 - 180
    lat_rad = math.atan(math.sinh(math.pi * (1 - 2 * world_y / world_size)))
    lat = math.degrees(lat_rad)
    
    return lat, lon


def get_viewport_bbox(center_lat, center_lon, zoom, buffer=0.1, screen_width=None, screen_height=None):
    """Calculate bounding box for current viewport with optional buffer"""
    if screen_width is None:
        screen_width = config.SCREEN_WIDTH
    if screen_height is None:
        screen_height = config.SCREEN_HEIGHT
    
    mpp = meters_per_pixel(center_lat, zoom)
    
    # Screen dimensions in meters
    screen_width_m = screen_width * mpp
    screen_height_m = screen_height * mpp
    
    # Convert to degrees (approximate)
    lat_range = (screen_height_m / 2) / 111000
    lon_range = (screen_width_m / 2) / (111000 * math.cos(math.radians(center_lat)))
    
    # Add buffer
    lat_range *= (1 + buffer)
    lon_range *= (1 + buffer)
    
    return {
        'min_lat': center_lat - lat_range,
        'max_lat': center_lat + lat_range,
        'min_lon': center_lon - lon_range,
        'max_lon': center_lon + lon_range
    }


def haversine_distance(lat1, lon1, lat2, lon2):
    """Calculate distance between two points in kilometers"""
    R = 6371  # Earth's radius in km
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat/2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon/2)**2
    c = 2 * math.asin(math.sqrt(a))
    return R * c


def calc_zoom_for_distance(distance_km, padding=2.0):
    """Calculate zoom level to fit a given distance on screen"""
    # Required view size with padding
    required_km = distance_km * padding
    
    # Approximate screen coverage at each zoom
    # These are rough estimates for 480px screen at mid-latitudes
    if required_km <= 0.4:
        return 18
    elif required_km <= 0.8:
        return 17
    elif required_km <= 1.6:
        return 16
    elif required_km <= 3.2:
        return 15
    else:
        return 14


def simplify_coords(coords, zoom, min_pixel_gap=3):
    """
    Reduce point density based on screen distance at given zoom.
    Uses degree-space estimation to avoid expensive pixel conversions.
    
    Args:
        coords: List of (lat, lon) tuples
        zoom: Current zoom level
        min_pixel_gap: Minimum pixels between kept points
    
    Returns:
        Simplified list of (lat, lon) tuples
    """
    if len(coords) <= 2:
        return coords
    
    # Degrees per pixel at this zoom (approximate)
    deg_per_pixel = 360 / (2 ** zoom * 256)
    min_deg_gap = min_pixel_gap * deg_per_pixel
    min_deg_gap_sq = min_deg_gap ** 2  # Avoid sqrt
    
    simplified = [coords[0]]  # Always keep first
    last_lat, last_lon = coords[0]
    
    for lat, lon in coords[1:-1]:
        # Squared distance in degree-space (fast, no sqrt)
        dist_sq = (lat - last_lat)**2 + (lon - last_lon)**2
        
        if dist_sq >= min_deg_gap_sq:
            simplified.append((lat, lon))
            last_lat, last_lon = lat, lon
    
    simplified.append(coords[-1])  # Always keep last
    return simplified


def clip_line_to_bbox(coords, bbox):
    """
    Hard clip a line to bounding box, trimming segments at edges.
    
    Args:
        coords: List of (lat, lon) tuples
        bbox: Dict with min_lat, max_lat, min_lon, max_lon
              OR tuple (min_lon, max_lon, min_lat, max_lat)
    
    Returns:
        List of (lat, lon) tuples, clipped to bbox
    """
    if len(coords) < 2:
        return coords
    
    # Handle both dict and tuple bbox formats
    if isinstance(bbox, dict):
        min_lat, max_lat = bbox['min_lat'], bbox['max_lat']
        min_lon, max_lon = bbox['min_lon'], bbox['max_lon']
    else:
        min_lon, max_lon, min_lat, max_lat = bbox
    
    def inside(lat, lon):
        return min_lat <= lat <= max_lat and min_lon <= lon <= max_lon
    
    def intersect_edge(lat1, lon1, lat2, lon2):
        """Find intersection points with bbox edges"""
        points = []
        dlat, dlon = lat2 - lat1, lon2 - lon1
        
        # Check each edge
        for edge_val, is_lat in [
            (min_lat, True), (max_lat, True),
            (min_lon, False), (max_lon, False)
        ]:
            if is_lat:
                if dlat == 0:
                    continue
                t = (edge_val - lat1) / dlat
            else:
                if dlon == 0:
                    continue
                t = (edge_val - lon1) / dlon
            
            if 0 < t < 1:
                clip_lat = lat1 + t * dlat
                clip_lon = lon1 + t * dlon
                # Verify point is on bbox edge (within bounds)
                if min_lat <= clip_lat <= max_lat and min_lon <= clip_lon <= max_lon:
                    points.append((t, clip_lat, clip_lon))
        
        # Sort by parameter t to get entry/exit order
        points.sort(key=lambda x: x[0])
        return [(lat, lon) for _, lat, lon in points]
    
    clipped = []
    prev_lat, prev_lon = coords[0]
    prev_inside = inside(prev_lat, prev_lon)
    
    if prev_inside:
        clipped.append((prev_lat, prev_lon))
    
    for lat, lon in coords[1:]:
        curr_inside = inside(lat, lon)
        
        if prev_inside and curr_inside:
            # Both inside - keep point
            clipped.append((lat, lon))
        elif prev_inside and not curr_inside:
            # Exiting bbox - add intersection
            intersections = intersect_edge(prev_lat, prev_lon, lat, lon)
            if intersections:
                clipped.append(intersections[0])
        elif not prev_inside and curr_inside:
            # Entering bbox - add intersection then point
            intersections = intersect_edge(prev_lat, prev_lon, lat, lon)
            if intersections:
                clipped.append(intersections[-1])
            clipped.append((lat, lon))
        else:
            # Both outside - check if line crosses bbox
            intersections = intersect_edge(prev_lat, prev_lon, lat, lon)
            if len(intersections) >= 2:
                clipped.extend(intersections[:2])
        
        prev_lat, prev_lon = lat, lon
        prev_inside = curr_inside
    
    return clipped
