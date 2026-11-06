"""Geo: location masking, locality boundaries, place search and public geo queries (P3-I06).

Design and reasons: docs/adr/0005-geo-location-masking.md. No models of its own: it works on
`listings.Home` (exact pin + masked public point) and `listings.Locality` (boundaries).
"""
