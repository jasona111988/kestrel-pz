"""
ATLAS Database
SpatiaLite interface for vector map data
Supports dual database setup: roads + TIGER address ranges
"""

import os
import json
import sqlite3
import math
import re

# Handle different import structures
try:
    from . import config
except ImportError:
    import config

# Get the directory where this module is located
MODULE_DIR = os.path.dirname(os.path.abspath(__file__))


class MapDatabase:
    """Interface to roads/map data"""
    
    def __init__(self, db_path=None, json_path=None):
        # config.ROADS_DB is absolute and resolves against sat_nav/, so it
        # works regardless of parent-directory name or current working dir.
        self.db_path = db_path if db_path else config.ROADS_DB

        self.json_path = json_path or os.path.join(MODULE_DIR, config.JSON_CACHE_PATH)
        self.conn = None
        self.use_spatialite = False
        self.has_spatialite_funcs = False
        self.json_features = None
        
        # Try SpatiaLite first, fall back to JSON
        if os.path.exists(self.db_path):
            self._open_spatialite()
        elif os.path.exists(self.json_path):
            self._load_json()
        else:
            print(f"WARNING: No map data found at {self.db_path} or {self.json_path}")
    
    def _open_spatialite(self):
        """Open SpatiaLite database"""
        try:
            self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self.conn.enable_load_extension(True)
            
            self.has_spatialite_funcs = False
            for ext_name in ['mod_spatialite', 'libspatialite', 'spatialite']:
                try:
                    self.conn.execute(f"SELECT load_extension('{ext_name}')")
                    self.has_spatialite_funcs = True
                    break
                except:
                    continue
            
            if not self.has_spatialite_funcs:
                print("Note: SpatiaLite extension not loaded, using basic SQLite")
            
            self.use_spatialite = True
            print(f"Opened database: {self.db_path}")
            
        except Exception as e:
            print(f"Error opening database: {e}")
            self._load_json()
    
    def _load_json(self):
        """Load JSON cache as fallback"""
        if not os.path.exists(self.json_path):
            return
        
        print(f"Loading JSON cache: {self.json_path}")
        with open(self.json_path, 'r') as f:
            osm_data = json.load(f)
        
        self.json_features = self._parse_osm_json(osm_data)
        print(f"Loaded {sum(len(v) for v in self.json_features.values())} features")
    
    def _parse_osm_json(self, osm_data):
        """Parse OSM JSON into feature categories"""
        features = {
            'motorway': [], 'trunk': [], 'primary': [], 'secondary': [],
            'tertiary': [], 'residential': [], 'unclassified': [], 'service': [],
            'coastline': [], 'river': [], 'stream': [], 'water': []
        }
        
        if not osm_data or 'elements' not in osm_data:
            return features
        
        for element in osm_data['elements']:
            if element['type'] != 'way' or 'geometry' not in element:
                continue
            
            coords = [(node['lat'], node['lon']) for node in element['geometry']]
            tags = element.get('tags', {})
            
            if len(coords) > 30:
                simplified = [coords[0]]
                for i in range(2, len(coords) - 1, 2):
                    simplified.append(coords[i])
                simplified.append(coords[-1])
                coords = simplified
            
            if 'highway' in tags:
                hw_type = tags['highway']
                if hw_type in features:
                    features[hw_type].append(coords)
                elif hw_type in ['motorway_link', 'trunk_link']:
                    features['motorway'].append(coords)
                elif hw_type in ['primary_link']:
                    features['primary'].append(coords)
            
            if tags.get('natural') == 'coastline':
                features['coastline'].append(coords)
            elif tags.get('natural') == 'water':
                features['water'].append(coords)
            elif tags.get('waterway') == 'river':
                features['river'].append(coords)
            elif tags.get('waterway') == 'stream':
                features['stream'].append(coords)
        
        return features
    
    def query_roads(self, bbox, zoom):
        """Query roads within bounding box"""
        if self.use_spatialite and self.conn:
            return self._query_roads_spatialite(bbox, zoom)
        elif self.json_features:
            return self._query_roads_json(bbox, zoom)
        return []
    
    def _query_roads_spatialite(self, bbox, zoom):
        """Query roads from SpatiaLite database"""
        results = []
        
        if zoom >= 15:
            highway_types = "('motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'residential', 'unclassified', 'service', 'motorway_link', 'trunk_link', 'primary_link')"
        elif zoom >= 12:
            highway_types = "('motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'motorway_link', 'trunk_link', 'primary_link')"
        elif zoom >= 10:
            highway_types = "('motorway', 'trunk', 'primary', 'secondary', 'motorway_link', 'trunk_link', 'primary_link')"
        elif zoom >= 8:
            highway_types = "('motorway', 'trunk', 'primary', 'motorway_link', 'trunk_link')"
        else:
            highway_types = "('motorway', 'trunk', 'motorway_link', 'trunk_link')"
        
        limit = 5000 if zoom >= 14 else 2000 if zoom >= 10 else 1000
        
        if not self.has_spatialite_funcs:
            return results
        
        try:
            query = f"""
                SELECT highway, AsText(GEOMETRY)
                FROM lines 
                WHERE highway IN {highway_types}
                AND ROWID IN (
                    SELECT pkid FROM idx_lines_GEOMETRY
                    WHERE xmax >= ? AND xmin <= ? AND ymax >= ? AND ymin <= ?
                )
                LIMIT {limit}
            """
            cursor = self.conn.execute(query, 
                (bbox['min_lon'], bbox['max_lon'], bbox['min_lat'], bbox['max_lat']))
            
            for row in cursor:
                road_type = row[0]
                coords = self._parse_wkt_linestring(row[1])
                if coords:
                    results.append((road_type, coords))
                    
        except Exception as e:
            print(f"Road query failed: {e}")
        
        return results
    
    def _query_roads_json(self, bbox, zoom):
        """Query roads from JSON features"""
        results = []
        
        road_types = ['motorway', 'trunk', 'primary', 'secondary', 
                      'tertiary', 'residential', 'unclassified', 'service']
        
        for road_type in road_types:
            style = config.ROAD_STYLES.get(road_type)
            if style and zoom < style[2]:
                continue
            
            for coords in self.json_features.get(road_type, []):
                if self._coords_in_bbox(coords, bbox):
                    results.append((road_type, coords))
        
        return results
    
    def query_water(self, bbox, zoom):
        """Query water features"""
        if self.use_spatialite and self.conn:
            return self._query_water_spatialite(bbox, zoom)
        elif self.json_features:
            return self._query_water_json(bbox, zoom)
        return []
    
    def _query_water_spatialite(self, bbox, zoom):
        """Query water from SpatiaLite database"""
        results = []
        
        if not self.has_spatialite_funcs or zoom < 8:
            return results
        
        try:
            query = """
                SELECT waterway, AsText(GEOMETRY)
                FROM lines 
                WHERE waterway IS NOT NULL
                AND ROWID IN (
                    SELECT pkid FROM idx_lines_GEOMETRY
                    WHERE xmax >= ? AND xmin <= ? AND ymax >= ? AND ymin <= ?
                )
                LIMIT 5000
            """
            cursor = self.conn.execute(query,
                (bbox['min_lon'], bbox['max_lon'], bbox['min_lat'], bbox['max_lat']))
            
            for row in cursor:
                water_type = row[0]
                coords = self._parse_wkt_linestring(row[1])
                if coords:
                    results.append((water_type, coords))
        except Exception as e:
            print(f"Water query failed: {e}")
        
        return results
    
    def _query_water_json(self, bbox, zoom):
        """Query water from JSON features"""
        results = []
        
        water_types = ['coastline', 'river', 'stream', 'water']
        
        for water_type in water_types:
            style = config.WATER_STYLES.get(water_type)
            if style and zoom < style[2]:
                continue
            
            for coords in self.json_features.get(water_type, []):
                if self._coords_in_bbox(coords, bbox):
                    results.append((water_type, coords))
        
        return results
    
    def query_boundaries(self, bbox, zoom):
        """Query administrative boundaries"""
        if not self.use_spatialite or not self.conn or not self.has_spatialite_funcs:
            return []
        
        results = []
        
        if zoom <= 8:
            admin_levels = "('4')"
            limit = 100
        elif zoom <= 10:
            admin_levels = "('4', '6')"
            limit = 500
        else:
            admin_levels = "('4', '6')"
            limit = 1000
        
        try:
            query = f'''
                SELECT admin_level, AsText(GEOMETRY)
                FROM boundaries
                WHERE admin_level IN {admin_levels}
                AND ROWID IN (
                    SELECT pkid FROM idx_boundaries_GEOMETRY
                    WHERE xmax >= ? AND xmin <= ? AND ymax >= ? AND ymin <= ?
                )
                LIMIT {limit}
            '''
            
            cursor = self.conn.execute(query,
                (bbox['min_lon'], bbox['max_lon'], bbox['min_lat'], bbox['max_lat']))
            
            for row in cursor:
                admin_level = row[0]
                wkt = row[1]
                if wkt:
                    results.append((admin_level, wkt))
                    
        except Exception as e:
            print(f"Boundary query failed: {e}")
        
        return results
    
    def _coords_in_bbox(self, coords, bbox):
        """Check if any coordinate is within bounding box"""
        for lat, lon in coords:
            if (bbox['min_lat'] <= lat <= bbox['max_lat'] and
                bbox['min_lon'] <= lon <= bbox['max_lon']):
                return True
        return False
    
    def _parse_wkt_linestring(self, wkt):
        """Parse WKT LINESTRING to coordinate list"""
        if not wkt or 'LINESTRING' not in wkt:
            return None
        
        try:
            coords_str = wkt.split('(')[1].split(')')[0]
            coords = []
            for point in coords_str.split(','):
                parts = point.strip().split(' ')
                lon, lat = float(parts[0]), float(parts[1])
                coords.append((lat, lon))
            return coords
        except:
            return None
    
    def close(self):
        """Close database connection"""
        if self.conn:
            self.conn.close()
            self.conn = None


# The address finder now lives in geocoder.py (Pi Zero 2W database).
from .geocoder import TigerGeocoder  # noqa: E402,F401
