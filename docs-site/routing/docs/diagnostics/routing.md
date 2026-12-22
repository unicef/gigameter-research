!!! warning "Unversioned draft"
    This track has no released methodology yet. This page can change without a version bump.

# Why was this speed test slow?

This track asks one question: when a school's speed test is slow, what caused it?

## What M-Lab already covers

M-Lab publishes [GIGA Traceroute Studies](https://giga-traceroutes.measurementlab.net), a country-by-country view of the routes taken by M-Lab speed tests run at Giga-connected schools. For each country it summarises path length, exchange-point crossings, dependence on transit countries, latency, loss and performance over time. This track uses that work and does not build its own route maps.

## Planned labels

Each speed test would get zero or more labels:

| Label | Meaning |
| --- | --- |
| Server in another country | The test ran against a server outside the school's country. In some countries this is every test. |
| Phone hotspot | The test ran over a phone hotspot, not the school network. |
| Device probably not at the school | The geofencing track places the device away from the school. |

None of these labels is built yet.

A label describes the test. It does not prove what caused the slow result.

## Delay under load

Delay under load is how much round-trip time rises while a test is running. It is not planned as a label for single tests, because early checks found that one test is a weak reading. The median rise over several tests from the same school, against servers in one country, gave steadier results. It is still being tested as a way to compare groups of schools.

A rise does not show where the delay happens: the school's Wi-Fi, its router and the ISP look the same in this data.

## Out of scope for now

Reports that compare an ISP's results against its contract are out of scope. They need the contracted speeds for each school and a fair choice of test server.

## NDT7 fields

These fields come from the `results` JSON of an NDT7 test. Kernel fields are recorded on the M-Lab server.

| Field | JSON path | Units | Notes |
| --- | --- | --- | --- |
| Download throughput | `NDTResult.S2C.LastClientMeasurement.MeanClientMbps` | Mbps | Mean download throughput reported by the client. |
| Upload throughput | `NDTResult.C2S.LastClientMeasurement.MeanClientMbps` | Mbps | Mean upload throughput reported by the client. |
| Smoothed RTT | `NDTResult.S2C.LastServerMeasurement.TCPInfo.RTT` | µs (divide by 1000 for ms) | The kernel's smoothed round-trip time in the last server snapshot. One value, not a series. The last snapshot can come well before the test ends. |
| Minimum RTT | `NDTResult.S2C.LastServerMeasurement.TCPInfo.MinRTT` | µs (divide by 1000 for ms) | Lowest round-trip time the kernel recorded for the connection. Not a true unloaded baseline. |
| RTT increase | RTT − MinRTT | µs | A rough sign of delay added under load. See [Delay under load](#delay-under-load). |
| Retransmitted segments | `NDTResult.S2C.LastServerMeasurement.TCPInfo.TotalRetrans` | Count | Segments with retransmitted data. Congestion and link loss both cause retransmissions, so this is not packet loss. |
| BBR bandwidth | `NDTResult.S2C.LastServerMeasurement.BBRInfo.BW` | bytes/s (× 8 / 1e6 for Mbps) | Maximum server-to-client bandwidth estimated by BBR. |

[ADR 0009](/gigameter-research/adr/0009-sql-conventions/) defines a retransmission ratio as `BytesRetrans / BytesSent` and reports `BBRInfo.BW` in Mbps.
