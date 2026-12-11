-- ==============================================================================
-- Script Name:     fetch_spatial_confidence_ledger_coverage.sql
-- Purpose:         Coverage counts for the ledger build's manifests, per country
--                  and month_utc, with the ledger query's filters and data_as_of
--                  cutoff. rows_total and schools_any count every row;
--                  rows_with_coords and schools_with_coords count only rows with
--                  detected coordinates, which the ledger keeps. month_utc is a
--                  UTC calendar month for coverage and provenance only, never
--                  an analysis window.
-- Dialect:         Trino / Presto
-- Parameters:      Positional bind parameters, in this order:
--                  1. min_app_version, e.g. '2.0.2'
--                  2. data_as_of, a UTC timestamp, e.g. '2026-12-10 17:15:00 UTC'
-- ==============================================================================

WITH school_lookup AS (
    SELECT
        school.giga_id_school AS school_id_giga,
        UPPER(TRIM(country.iso3_format)) AS iso3_code
    FROM gigameter_production_db.public.school
    LEFT JOIN gigameter_production_db.public.country
        ON country.id = school.country_id
    WHERE school.deleted IS NULL
),

measurements_filtered AS (
    SELECT
        m.giga_id_school AS school_id_giga,
        DATE_FORMAT(m.created_at AT TIME ZONE 'UTC', '%Y-%m') AS month_utc,

        -- The ledger query's coordinate filter, kept as a flag
        (m.detected_latitude IS NOT NULL AND m.detected_longitude IS NOT NULL) AS has_coords

    FROM gigameter_production_db.public.measurements m
    WHERE m.source = 'DailyCheckApp'
      AND TRY(TRANSFORM(SPLIT(REGEXP_EXTRACT(m.app_version, '^[0-9]+(\.[0-9]+)*'), '.'), x -> CAST(x AS INTEGER)))
          >= TRANSFORM(SPLIT(CAST(? AS VARCHAR), '.'), x -> CAST(x AS INTEGER))
      AND m.created_at < CAST(? AS TIMESTAMP(6) WITH TIME ZONE)
)

SELECT
    s.iso3_code,
    mf.month_utc,
    COUNT(*) AS rows_total,
    COUNT_IF(mf.has_coords) AS rows_with_coords,
    COUNT(DISTINCT mf.school_id_giga) AS schools_any,
    COUNT(DISTINCT IF(mf.has_coords, mf.school_id_giga)) AS schools_with_coords

FROM measurements_filtered mf
INNER JOIN school_lookup s
    ON mf.school_id_giga = s.school_id_giga
GROUP BY s.iso3_code, mf.month_utc
ORDER BY s.iso3_code, mf.month_utc
