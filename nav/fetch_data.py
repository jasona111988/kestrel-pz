#!/usr/bin/env python3
"""
ATLAS Data Fetcher
Downloads OSM data from Overpass API for testing
"""

import json
import math
import sys

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False
    print("ERROR: Install requests library: pip3 install requests")
    sys.exit(1)


def fetch_osm_data(lat, lon, coverage_km=10.0, output_file="osm_cache_z14.json"):
    """Fetch OSM data from Overpass API"""
    
    radius_km = coverage_km / 2
    overpass_url = "http://overpass-api.de/api/interpreter"
    
    # Calculate bounding box
    lat_offset = radius_km / 111.0
    lon_offset = radius_km / (111.0 * math.cos(math.radians(lat)))
    
    bbox = f"{lat - lat_offset},{lon - lon_offset},{lat + lat_offset},{lon + lon_offset}"
    
    # Query for roads + water
    query = f"""
    [out:json][timeout:60];
    (
      way["highway"~"motorway|trunk|primary|secondary|tertiary|residential|unclassified|service"]({bbox});
      way["natural"="coastline"]({bbox});
      way["natural"="water"]({bbox});
      way["waterway"~"river|stream|canal"]({bbox});
    );
    out geom;
    """
    
    print(f"Fetching OSM data for {lat:.4f}, {lon:.4f}")
    print(f"Coverage: {coverage_km}km diameter")
    print(f"Bounding box: {bbox}")
    print()
    
    try:
        print("Downloading from Overpass API...")
        response = requests.post(overpass_url, data={'data': query}, timeout=60)
        response.raise_for_status()
        data = response.json()
        
        num_features = len(data.get('elements', []))
        print(f"Downloaded {num_features} features")
        
        # Count by type
        types = {}
        for element in data.get('elements', []):
            tags = element.get('tags', {})
            if 'highway' in tags:
                hw = tags['highway']
                types[hw] = types.get(hw, 0) + 1
            elif 'natural' in tags:
                types[tags['natural']] = types.get(tags['natural'], 0) + 1
            elif 'waterway' in tags:
                types[tags['waterway']] = types.get(tags['waterway'], 0) + 1
        
        print("\nFeature breakdown:")
        for t, count in sorted(types.items(), key=lambda x: -x[1]):
            print(f"  {t}: {count}")
        
        # Save to file
        print(f"\nSaving to {output_file}...")
        with open(output_file, 'w') as f:
            json.dump(data, f)
        
        # File size
        import os
        size_mb = os.path.getsize(output_file) / (1024 * 1024)
        print(f"Saved! File size: {size_mb:.2f} MB")
        
        return data
        
    except requests.exceptions.Timeout:
        print("ERROR: Request timed out. Try a smaller area.")
        return None
    except requests.exceptions.RequestException as e:
        print(f"ERROR: {e}")
        return None


def main():
    # Default: Riverside, CA area
    lat = 33.98113
    lon = -117.38311
    coverage = 10.0
    
    # Parse arguments
    if len(sys.argv) >= 3:
        try:
            lat = float(sys.argv[1])
            lon = float(sys.argv[2])
        except ValueError:
            print("Usage: python3 fetch_data.py [lat] [lon] [coverage_km]")
            sys.exit(1)
    
    if len(sys.argv) >= 4:
        try:
            coverage = float(sys.argv[3])
        except ValueError:
            pass
    
    print("=" * 60)
    print("ATLAS Data Fetcher")
    print("=" * 60)
    
    fetch_osm_data(lat, lon, coverage)
    
    print()
    print("Done! You can now run: python3 -m atlas")


if __name__ == "__main__":
    main()
