// Native projection, sectioning and depth testing. All coordinates stay in model units
// until projection to the page; exported strokes are never rasterized.
#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <memory>
#include <stdexcept>
#include <type_traits>
#include <unordered_map>
#include <utility>
#include <vector>

namespace py = pybind11;

namespace {
constexpr double epsilon = 1e-7;
constexpr double pi = 3.141592653589793;

struct Point {
    double x, y, z;
    Point operator+(Point b) const { return {x + b.x, y + b.y, z + b.z}; }
    Point operator-(Point b) const { return {x - b.x, y - b.y, z - b.z}; }
    Point operator*(double s) const { return {x * s, y * s, z * s}; }
    double dot(Point b) const { return x * b.x + y * b.y + z * b.z; }
    Point cross(Point b) const { return {y * b.z - z * b.y, z * b.x - x * b.z, x * b.y - y * b.x}; }
    Point unit() const {
        const auto length = std::sqrt(dot(*this));
        return length > epsilon ? *this * (1 / length) : Point{};
    }
};

struct Camera {
    Point right, up, back;
    Camera(double azimuth, double elevation) {
        back = {std::cos(elevation) * std::cos(azimuth), std::sin(elevation),
                std::cos(elevation) * std::sin(azimuth)};
        right = {std::sin(azimuth), 0, -std::cos(azimuth)};
        up = back.cross(right);
    }
    Point project(Point point) const { return {point.dot(right), -point.dot(up), point.dot(back)}; }
};

struct Plane {
    Point normal;
    double level;
    double distance(Point point) const { return normal.dot(point) - level; }
};

struct Face {
    std::array<uint32_t, 3> points;
    Point normal;
    int object;
};

struct Edge {
    uint32_t a, b;
    int first, second;
};

// The edge vector owns the keys. Each hash slot needs only its index into that vector.
class EdgeLookup {
    std::vector<Edge>& edges;
    std::vector<uint32_t> slots;

    size_t locate(uint32_t a, uint32_t b) const {
        auto key = (uint64_t(a) << 32) | b;
        key = (key ^ (key >> 33)) * 0xff51afd7ed558ccdULL;
        key = (key ^ (key >> 33)) * 0xc4ceb9fe1a85ec53ULL;
        const size_t mask = slots.size() - 1;
        size_t slot = (key ^ (key >> 33)) & mask;
        while (slots[slot]) {
            const auto& edge = edges[slots[slot] - 1];
            if (edge.a == a && edge.b == b) break;
            slot = (slot + 1) & mask;
        }
        return slot;
    }

public:
    explicit EdgeLookup(std::vector<Edge>& storage) : edges(storage) {}

    void reserve(size_t expected) {
        size_t capacity = 16;
        while (capacity - capacity / 4 <= expected) capacity *= 2;
        slots.assign(capacity, 0);
        for (size_t i = 0; i < edges.size(); ++i)
            slots[locate(edges[i].a, edges[i].b)] = uint32_t(i + 1);
    }

    void add(uint32_t a, uint32_t b, int face) {
        auto slot = locate(a, b);
        if (slots[slot]) {
            auto& edge = edges[slots[slot] - 1];
            if (edge.second < 0) edge.second = face;
            return;
        }
        if (edges.size() >= slots.size() - slots.size() / 4) {
            reserve(edges.size());
            slot = locate(a, b);
        }
        edges.push_back({a, b, face, -1});
        slots[slot] = uint32_t(edges.size());
    }
};

struct Segment {
    Point a, b;
    int object;
};

struct MeshStroke {
    Point a, b, first, second;
    int object;
};

struct Cap {
    std::array<Point, 3> points;
    int object;
};

struct PointKey {
    int64_t x, y, z;
    explicit PointKey(Point point)
        : x(std::llround(point.x * 100000)), y(std::llround(point.y * 100000)), z(std::llround(point.z * 100000)) {}
    bool operator==(const PointKey& b) const { return x == b.x && y == b.y && z == b.z; }
};

struct PointHash {
    size_t operator()(const PointKey& point) const {
        return uint64_t(point.x) * 0x517cc1b727220a95ULL
             ^ uint64_t(point.y) * 0x783139a0651a8393ULL
             ^ uint64_t(point.z) * 0x4f74430c22a54005ULL;
    }
};

Point crossing(Point a, Point b, double da, double db) {
    return a + (b - a) * (da / (da - db));
}

bool trim_line(Point& a, Point& b, const Plane& plane) {
    const double da = plane.distance(a), db = plane.distance(b);
    if (da > epsilon && db > epsilon) return false;
    if (da > epsilon) a = crossing(a, b, da, db);
    else if (db > epsilon) b = crossing(a, b, da, db);
    return true;
}

using Polygon = std::vector<Point>;
using Line = std::array<double, 6>;

void trim_polygon(Polygon& points, Polygon& next, const Plane& plane) {
    next.clear();
    for (size_t i = 0; i < points.size(); ++i) {
        const auto a = points[i], b = points[(i + 1) % points.size()];
        const auto da = plane.distance(a), db = plane.distance(b);
        if (da <= epsilon) next.push_back(a);
        if ((da < -epsilon && db > epsilon) || (da > epsilon && db < -epsilon))
            next.push_back(crossing(a, b, da, db));
    }
    points.swap(next);
}

struct Page {
    double width, height, scale, origin_x, origin_y;
    double focal_distance, cut_depth, pivot_x, pivot_y;
    Point map(Point view) const {
        if (focal_distance > 0) {
            const double distance = (std::max)(focal_distance * .01, focal_distance + cut_depth - view.z);
            const double magnification = focal_distance / distance;
            view.x = pivot_x + (view.x - pivot_x) * magnification;
            view.y = pivot_y + (view.y - pivot_y) * magnification;
            view.z = cut_depth + focal_distance * (magnification - 1);
        }
        return {origin_x + view.x * scale, origin_y + view.y * scale, view.z};
    }
};

class Depth {
    struct Tile {
        double front = -std::numeric_limits<double>::infinity();
        std::vector<uint32_t> faces;
    };

    struct Candidates {
        int shift, columns;
        std::vector<Tile> tiles;

        Candidates(int width, int height, int shift)
            : shift(shift), columns(((width - 1) >> shift) + 1),
              tiles(size_t(((height - 1) >> shift) + 1) * columns) {}

        Tile& tile(int x, int y) { return tiles[size_t(y) * columns + x]; }
        const Tile& at(int x, int y) const { return tiles[size_t(y >> shift) * columns + (x >> shift)]; }
    };

    struct Surface {
        Point origin;
        double ux, uy, vx, vy, dz_b, dz_c, front;

        bool covers(Point p) const {
            const double dx = p.x - origin.x, dy = p.y - origin.y;
            const double u = dx * ux + dy * uy, v = dx * vx + dy * vy;
            return u >= -epsilon && v >= -epsilon && u + v <= 1 + epsilon &&
                   origin.z + u * dz_b + v * dz_c > p.z;
        }
    };
    int width, height;
    double pixels;
    std::vector<float> values;
    std::vector<uint32_t> owners;
    std::vector<float> mesh_values;
    std::vector<uint32_t> mesh_owners;
    std::vector<uint8_t> analytic_surfaces;
    std::vector<Surface> surfaces{{}};
    std::array<Candidates, 3> grids;

    bool occluded(uint32_t face, Point p) const {
        return face && surfaces[face].covers(p);
    }

public:
    bool visible_at(Point p, bool mesh_only = false) const {
        // The raster identifies candidate faces. Evaluate them at the stroke, since the
        // depth at a nearby pixel centre may differ substantially on a sloped face.
        const int x = int(std::floor(p.x * pixels - .5)), y = int(std::floor(p.y * pixels - .5));
        const int left = std::clamp(x, 0, width - 1), right = std::clamp(x + 1, 0, width - 1);
        const auto top = size_t(std::clamp(y, 0, height - 1)) * width;
        const auto bottom = size_t(std::clamp(y + 1, 0, height - 1)) * width;
        p.z += 1e-5;
        const auto& samples = mesh_only ? mesh_owners : owners;
        const auto first = samples[top + left], second = samples[top + right];
        const auto third = samples[bottom + left], fourth = samples[bottom + right];
        if (occluded(first, p) || (second != first && occluded(second, p)) ||
            (third != first && occluded(third, p)) || (fourth != first && occluded(fourth, p))) return false;

        // A visible gap between the four raster samples can actually fall on a thin
        // triangle or on the next facet of a densely tessellated surface.
        const int column = std::clamp(int(p.x * pixels), 0, width - 1);
        const int row = std::clamp(int(p.y * pixels), 0, height - 1);
        for (const auto& grid : grids) {
            const auto& tile = grid.at(column, row);
            if (tile.front <= p.z) continue;
            for (auto face : tile.faces) {
                if (mesh_only && analytic_surfaces[face]) continue;
                const auto& surface = surfaces[face];
                if (surface.front > p.z && surface.covers(p)) return false;
            }
        }
        return true;
    }

    Depth(double width_mm, double height_mm, bool detail, bool mixed)
        : Depth(width_mm, height_mm, std::min(detail ? 5.0 : 3.5,
                                             (detail ? 2300 : 1600) / std::max(width_mm, height_mm)), mixed) {}

private:
    Depth(double width_mm, double height_mm, double budget, bool mixed)
        : width(static_cast<int>(std::ceil(width_mm * budget))),
          height(static_cast<int>(std::ceil(height_mm * budget))),
          pixels(budget),
          values(size_t(width) * height, -std::numeric_limits<float>::infinity()),
          owners(size_t(width) * height),
          mesh_values(mixed ? values.size() : 0, -std::numeric_limits<float>::infinity()),
          mesh_owners(mesh_values.size()),
          analytic_surfaces(mixed ? 1 : 0),
          grids{{{width, height, 3}, {width, height, 6}, {width, height, 9}}} {}

public:
    void reserve_surfaces(size_t count) {
        surfaces.reserve(count + 1);
        if (!analytic_surfaces.empty()) analytic_surfaces.reserve(count + 1);
    }

    void triangle(Point a, Point b, Point c, bool analytic) {
        const double det = (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
        if (std::abs(det) < epsilon) return;
        const auto lowest_x = std::max(0.0, std::floor(std::min({a.x, b.x, c.x}) * pixels));
        const auto lowest_y = std::max(0.0, std::floor(std::min({a.y, b.y, c.y}) * pixels));
        const auto highest_x = std::min(double(width - 1), std::ceil(std::max({a.x, b.x, c.x}) * pixels));
        const auto highest_y = std::min(double(height - 1), std::ceil(std::max({a.y, b.y, c.y}) * pixels));
        if (lowest_x > highest_x || lowest_y > highest_y) return;
        const int x0 = int(lowest_x), x1 = int(highest_x), y0 = int(lowest_y), y1 = int(highest_y);
        const double step_s = (c.y - a.y) / (det * pixels);
        const double step_t = (a.y - b.y) / (det * pixels);
        const double bx = b.x - a.x, cx = c.x - a.x, bz = b.z - a.z, cz = c.z - a.z;
        const double offset_x = x0 + .5 - a.x * pixels;
        const auto face = static_cast<uint32_t>(surfaces.size());
        const double front = std::max({a.z, b.z, c.z});
        surfaces.push_back({a, (c.y - a.y) / det, -cx / det, (a.y - b.y) / det, bx / det, bz, cz, front});
        const bool mixed = !mesh_values.empty();
        if (mixed) analytic_surfaces.push_back(analytic);
        // Page-spanning faces would otherwise be duplicated in thousands of bins.
        // Store each triangle at one level and use the same exact face test at every level.
        for (auto& grid : grids) {
            const int first_x = x0 >> grid.shift, last_x = x1 >> grid.shift;
            const int first_y = y0 >> grid.shift, last_y = y1 >> grid.shift;
            if ((last_x - first_x + 1) * (last_y - first_y + 1) > 64 && &grid != &grids.back()) continue;
            for (int y = first_y; y <= last_y; ++y)
                for (int x = first_x; x <= last_x; ++x) {
                    auto& tile = grid.tile(x, y);
                    tile.front = std::max(tile.front, front);
                    tile.faces.push_back(face);
                }
            break;
        }
        auto rasterize = [&](auto mesh_samples) {
            for (int y = y0; y <= y1; ++y) {
                const double offset_y = ((y + .5) / pixels - a.y) / det;
                double s = offset_x * step_s - offset_y * cx;
                double t = offset_x * step_t + offset_y * bx;
                const auto row_offset = size_t(y) * width;
                float* row = values.data() + row_offset;
                auto* face_row = owners.data() + row_offset;
                for (int x = x0; x <= x1; ++x) {
                    if (s >= -epsilon && t >= -epsilon && s + t <= 1 + epsilon) {
                        const float z = static_cast<float>(a.z + s * bz + t * cz);
                        if (z > row[x]) {
                            row[x] = z;
                            face_row[x] = face;
                        }
                        if constexpr (decltype(mesh_samples)::value) {
                            const auto index = row_offset + x;
                            if (z > mesh_values[index]) {
                                mesh_values[index] = z;
                                mesh_owners[index] = face;
                            }
                        }
                    }
                    s += step_s;
                    t += step_t;
                }
            }
        };
        if (mixed && !analytic) rasterize(std::true_type{});
        else rasterize(std::false_type{});
    }

    void mark_visible(Point a, Point b, int object, std::vector<Line>& lines, bool mesh_only) const {
        const auto span = b - a;
        const auto length = std::hypot(span.x, span.y);
        if (length < 0.01) return;
        const int steps = std::max(1, int(std::ceil(length * pixels)));
        bool previous = visible_at(a, mesh_only);
        double start = 0;
        auto flush = [&](double end) {
            const bool whole = start == 0 && end == 1;
            if (!whole && (end - start) * length * pixels < 1) return;
            const auto from = a + span * start, to = a + span * end;
            lines.push_back({from.x, from.y, to.x, to.y, (from.z + to.z) / 2, double(object)});
        };
        for (int i = 1; i <= steps; ++i) {
            const double t = double(i) / steps;
            const bool visible = visible_at(a + span * t, mesh_only);
            if (visible == previous) continue;
            // End each visible piece on its own side of the occlusion boundary.
            double low = double(i - 1) / steps, high = t;
            for (int j = 0; j < 4; ++j) {
                const double middle = (low + high) * .5;
                if (visible_at(a + span * middle, mesh_only) == previous) low = middle;
                else high = middle;
            }
            if (visible) start = high;
            else flush(low);
            previous = visible;
        }
        if (previous) flush(1);
    }
};

using CoordinateArray = py::array_t<double, py::array::c_style | py::array::forcecast>;
using ObjectGeometry = std::array<CoordinateArray, 4>;

template<size_t N>
py::array_t<double> rows(std::vector<std::array<double, N>>&& values) {
    using Rows = std::vector<std::array<double, N>>;
    const auto size = static_cast<py::ssize_t>(values.size());
    const auto width = static_cast<py::ssize_t>(N);
    if (!size) return py::array_t<double>({size, width});
    auto buffer = std::make_unique<Rows>(std::move(values));
    auto data = buffer->front().data();
    py::capsule owner(buffer.get(), [](void* source) { delete static_cast<Rows*>(source); });
    buffer.release();
    return py::array_t<double>({size, width}, data, owner);
}

// Mesh clipping uses the same surface partition as the web app. The tree keeps
// unrelated faces out of intersection and point-in-solid tests.
using Triangle = std::array<Point, 3>;

struct Bounds {
    Point low{INFINITY, INFINITY, INFINITY}, high{-INFINITY, -INFINITY, -INFINITY};

    void add(Point p) {
        low = {std::min(low.x, p.x), std::min(low.y, p.y), std::min(low.z, p.z)};
        high = {std::max(high.x, p.x), std::max(high.y, p.y), std::max(high.z, p.z)};
    }

    bool overlaps(const Bounds& b) const {
        return low.x <= b.high.x + epsilon && high.x >= b.low.x - epsilon &&
               low.y <= b.high.y + epsilon && high.y >= b.low.y - epsilon &&
               low.z <= b.high.z + epsilon && high.z >= b.low.z - epsilon;
    }

    bool contains(Point p) const {
        return low.x - epsilon <= p.x && p.x <= high.x + epsilon &&
               low.y - epsilon <= p.y && p.y <= high.y + epsilon &&
               low.z - epsilon <= p.z && p.z <= high.z + epsilon;
    }
};

template<size_t N>
Bounds bounds_of(const std::array<Point, N>& points) {
    Bounds bounds;
    for (auto point : points) bounds.add(point);
    return bounds;
}

class Surface {
    struct Facet { Triangle points; Bounds bounds; };
    struct Node { Bounds bounds; size_t first, end, right = 0; };
    std::vector<Facet> faces;
    std::vector<Node> nodes;

    void build(size_t first, size_t end) {
        Bounds bounds;
        for (size_t i = first; i < end; ++i) {
            bounds.add(faces[i].bounds.low);
            bounds.add(faces[i].bounds.high);
        }
        const size_t index = nodes.size();
        nodes.push_back({bounds, first, end});
        if (end - first <= 12) return;
        const auto size = bounds.high - bounds.low;
        Point axis{0, 0, 1};
        if (size.x >= std::max(size.y, size.z)) axis = {1, 0, 0};
        else if (size.y >= size.z) axis = {0, 1, 0};
        const auto middle = first + (end - first) / 2;
        std::nth_element(faces.begin() + first, faces.begin() + middle, faces.begin() + end,
            [&](const auto& a, const auto& b) {
                return (a.bounds.low + a.bounds.high).dot(axis) < (b.bounds.low + b.bounds.high).dot(axis);
            });
        build(first, middle);
        nodes[index].right = nodes.size();
        build(middle, end);
    }

    template<typename Visitor>
    void visit(size_t at, const Bounds& bounds, const Visitor& visitor) const {
        const auto& node = nodes[at];
        if (!node.bounds.overlaps(bounds)) return;
        if (node.right) {
            visit(at + 1, bounds, visitor);
            visit(node.right, bounds, visitor);
        } else {
            for (size_t i = node.first; i < node.end; ++i)
                if (faces[i].bounds.overlaps(bounds)) visitor(faces[i].points);
        }
    }

public:
    explicit Surface(const std::vector<Triangle>& triangles) {
        faces.reserve(triangles.size());
        for (const auto& tri : triangles) faces.push_back({tri, bounds_of(tri)});
        build(0, faces.size());
    }

    const Bounds& bounds() const { return nodes.front().bounds; }

    template<typename Visitor>
    void visit(const Bounds& bounds, const Visitor& visitor) const { visit(0, bounds, visitor); }

    std::vector<double> crossings(Point from, Point to) const {
        const auto delta = to - from;
        const auto length = std::sqrt(delta.dot(delta));
        const auto tolerance = epsilon / std::max(length, epsilon);
        std::vector<double> hits;
        visit(bounds_of(std::array{from, to}), [&](const auto& tri) {
            const auto side = tri[1] - tri[0], across = tri[2] - tri[0];
            const auto p = delta.cross(across), q = (from - tri[0]).cross(side);
            const double determinant = side.dot(p);
            if (std::abs(determinant) <= 1e-14 * length * std::sqrt(side.dot(side) * across.dot(across))) return;
            const auto u = (from - tri[0]).dot(p) / determinant, v = delta.dot(q) / determinant;
            const auto t = across.dot(q) / determinant;
            if (u >= -epsilon && v >= -epsilon && u + v <= 1 + epsilon && t >= -tolerance && t <= 1 + tolerance)
                hits.push_back(std::clamp(t, 0., 1.));
        });
        std::sort(hits.begin(), hits.end());
        hits.erase(std::unique(hits.begin(), hits.end(), [=](double a, double b) { return b - a < tolerance; }), hits.end());
        return hits;
    }

    bool contains(Point p) const {
        if (!bounds().contains(p)) return false;
        const auto reach = bounds().high.x - p.x + 1;
        const auto hits = crossings(p, p + Point{1, .37139, .19473} * reach);
        return !hits.empty() && (hits.front() == 0 || hits.size() % 2 == 1);
    }
};

// Split only where a triangle actually meets the other surface. Infinite planes
// are used to make convex pieces and each piece is classified by its centre.
using CutSegments = std::vector<std::array<Point, 2>>;

std::vector<Polygon> partition(const Triangle& face, const Surface& other, CutSegments* cuts = nullptr) {
    const auto normal = (face[1] - face[0]).cross(face[2] - face[0]).unit();
    if (normal.dot(normal) == 0) return {};
    std::array<Plane, 3> boundary;
    for (size_t i = 0; i < 3; ++i) {
        const auto outward = (face[(i + 1) % 3] - face[i]).cross(normal).unit();
        boundary[i] = {outward, outward.dot(face[i])};
    }
    std::vector<Plane> splits;
    other.visit(bounds_of(face), [&](const auto& tri) {
        const Plane plane{normal, normal.dot(face[0])};
        const std::array<double, 3> d{plane.distance(tri[0]), plane.distance(tri[1]), plane.distance(tri[2])};
        const auto [low, high] = std::minmax_element(d.begin(), d.end());
        if (*low > epsilon || *high < -epsilon || (*low >= -epsilon && *high <= epsilon)) return;
        std::array<Point, 3> intersections{};
        size_t count = 0;
        for (size_t i = 0; i < 3; ++i) {
            const auto j = (i + 1) % 3;
            if (std::abs(d[i]) <= epsilon) intersections[count++] = tri[i];
            else if ((d[i] < -epsilon && d[j] > epsilon) || (d[i] > epsilon && d[j] < -epsilon))
                intersections[count++] = crossing(tri[i], tri[j], d[i], d[j]);
        }
        if (count != 2) return;
        auto a = intersections[0], b = intersections[1];
        for (const auto& side : boundary) if (!trim_line(a, b, side)) return;
        const auto axis = (b - a).cross(normal).unit();
        if (axis.dot(axis) == 0) return;
        if (cuts) {
            const auto middle = (a + b) * .5;
            const auto probe = axis * (32 * epsilon);
            if (other.contains(middle + probe) != other.contains(middle - probe)) cuts->push_back({a, b});
        }
        const auto level = axis.dot(a);
        const auto coincides = [&](const auto& split) {
            const auto sign = axis.dot(split.normal);
            return std::abs(sign) > 1 - 1e-10 && std::abs(level - std::copysign(1., sign) * split.level) < epsilon;
        };
        if (std::none_of(splits.begin(), splits.end(), coincides)) splits.push_back({axis, level});
    });
    std::vector<Polygon> pieces{Polygon(face.begin(), face.end())};
    Polygon scratch;
    for (const auto& split : splits) {
        const auto before = pieces.size();
        for (size_t i = 0; i < before; ++i) {
            auto& piece = pieces[i];
            const auto [low, high] = std::minmax_element(piece.begin(), piece.end(), [&](Point a, Point b) {
                return split.normal.dot(a) < split.normal.dot(b);
            });
            if (split.distance(*low) >= -epsilon || split.distance(*high) <= epsilon) continue;
            Polygon outside = piece;
            trim_polygon(piece, scratch, split);
            trim_polygon(outside, scratch, {split.normal * -1, -split.level});
            pieces.push_back(std::move(outside));
        }
    }
    return pieces;
}

struct MeshEdge {
    Point a, b, first, second{};
    unsigned neighbours = 1;
};

std::vector<MeshEdge> mesh_edges(const std::vector<Triangle>& triangles) {
    std::unordered_map<PointKey, uint32_t, PointHash> vertices;
    std::unordered_map<uint64_t, size_t> adjacency;
    std::vector<MeshEdge> edges;
    for (const auto& tri : triangles) {
        const auto normal = (tri[1] - tri[0]).cross(tri[2] - tri[0]).unit();
        if (normal.dot(normal) == 0) continue;
        std::array<uint32_t, 3> ids;
        for (size_t i = 0; i < ids.size(); ++i)
            ids[i] = vertices.try_emplace(PointKey(tri[i]), uint32_t(vertices.size())).first->second;
        if (ids[0] == ids[1] || ids[1] == ids[2] || ids[2] == ids[0]) continue;
        for (size_t i = 0; i < ids.size(); ++i) {
            const auto j = (i + 1) % 3;
            const auto [low, high] = std::minmax(ids[i], ids[j]);
            const auto [at, inserted] = adjacency.try_emplace(uint64_t(low) << 32 | high, edges.size());
            if (inserted) edges.push_back({tri[i], tri[j], normal});
            else {
                auto& edge = edges[at->second];
                if (edge.neighbours++ == 1) edge.second = normal;
            }
        }
    }
    return edges;
}

template<size_t N>
std::vector<std::array<Point, N>> coordinates(const CoordinateArray& array) {
    if (array.ndim() != 3 || array.shape(1) != N || array.shape(2) != 3)
        throw std::invalid_argument("Unexpected shape for clipping geometry.");
    std::vector<std::array<Point, N>> result(array.shape(0));
    const auto values = array.unchecked<3>();
    for (size_t i = 0; i < result.size(); ++i)
        for (size_t j = 0; j < N; ++j)
            result[i][j] = {values(i, j, 0), values(i, j, 1), values(i, j, 2)};
    return result;
}

void append_triangle(std::vector<std::array<double, 9>>& out, Point a, Point b, Point c) {
    out.push_back({a.x, a.y, a.z, b.x, b.y, b.z, c.x, c.y, c.z});
}

Point centre(const Polygon& polygon) {
    Point point{};
    for (auto corner : polygon) point = point + corner;
    return point * (1. / polygon.size());
}

template<typename Emit>
void keep_line(const Surface& surface, Point a, Point b, bool keep_inside, const Emit& emit) {
    if (!surface.bounds().overlaps(bounds_of(std::array{a, b}))) {
        if (!keep_inside) emit(a, b);
        return;
    }
    const auto delta = b - a;
    auto hits = surface.crossings(a, b);
    hits.insert(hits.begin(), 0);
    hits.push_back(1);
    for (size_t i = 1; i < hits.size(); ++i) {
        const auto start = hits[i - 1], end = hits[i];
        if (end - start > 1e-10 && surface.contains(a + delta * ((start + end) / 2)) == keep_inside)
            emit(a + delta * start, a + delta * end);
    }
}

using Trace = std::array<double, 12>;

void append_trace(std::vector<Trace>& strokes, Point a, Point b, Point first = {}, Point second = {}) {
    strokes.push_back({a.x, a.y, a.z, b.x, b.y, b.z, first.x, first.y, first.z,
                       second.x, second.y, second.z});
}

void keep_mesh_edges(const std::vector<MeshEdge>& edges, const Surface& boundary, bool retain_inside,
                     double crease, std::vector<Trace>& strokes) {
    for (const auto& edge : edges) {
        const double alignment = std::abs(edge.first.dot(edge.second));
        const bool feature = edge.neighbours == 1 || alignment < crease;
        if (!feature && alignment >= 1 - epsilon) continue;
        keep_line(boundary, edge.a, edge.b, retain_inside, [&](Point a, Point b) {
            if (feature) append_trace(strokes, a, b);
            else append_trace(strokes, a, b, edge.first, edge.second);
        });
    }
}

class MeshClip {
    Surface cutter;
    std::vector<MeshEdge> cutter_edges;

    explicit MeshClip(const std::vector<Triangle>& triangles) : cutter(triangles), cutter_edges(mesh_edges(triangles)) {}

public:
    explicit MeshClip(const CoordinateArray& triangles) : MeshClip(coordinates<3>(triangles)) {}

    py::tuple apply(const CoordinateArray& mesh, const CoordinateArray& wire, bool keep_inside) const {
        std::vector<std::array<double, 9>> triangles, caps;
        std::vector<Line> lines;
        std::vector<Trace> strokes;
        {
            py::gil_scoped_release release;
            const auto source = coordinates<3>(mesh);
            const auto edges = mesh_edges(source);
            CutSegments intersections;
            for (const auto& face : source) {
                if (!cutter.bounds().overlaps(bounds_of(face))) {
                    if (!keep_inside) append_triangle(triangles, face[0], face[1], face[2]);
                    continue;
                }
                for (const auto& piece : partition(face, cutter, &intersections)) {
                    if (piece.size() < 3 || cutter.contains(centre(piece)) != keep_inside) continue;
                    for (size_t i = 1; i + 1 < piece.size(); ++i)
                        append_triangle(triangles, piece[0], piece[i], piece[i + 1]);
                }
            }
            keep_mesh_edges(edges, cutter, keep_inside, .9986, strokes);
            for (const auto& [a, b] : intersections) append_trace(strokes, a, b);
            if (!edges.empty() && std::all_of(edges.begin(), edges.end(), [](const auto& edge) { return edge.neighbours == 2; })) {
                const Surface solid(source);
                // Keep creases on the cutter. Shallow facets on round cutters only contribute silhouettes.
                keep_mesh_edges(cutter_edges, solid, true, .94, strokes);
                cutter.visit(solid.bounds(), [&](const auto& face) {
                    const auto shift = (face[1] - face[0]).cross(face[2] - face[0]).unit() * (32 * epsilon);
                    for (const auto& piece : partition(face, solid)) {
                        if (piece.size() < 3) continue;
                        const auto sample = centre(piece);
                        if (!solid.contains(sample + shift) || !solid.contains(sample - shift)) continue;
                        for (size_t i = 1; i + 1 < piece.size(); ++i) {
                            const auto a = piece[0], b = piece[i], c = piece[i + 1];
                            append_triangle(triangles, a, keep_inside ? b : c, keep_inside ? c : b);
                            caps.push_back(triangles.back());
                        }
                    }
                });
            }
            for (const auto& line : coordinates<2>(wire)) {
                keep_line(cutter, line[0], line[1], keep_inside, [&](Point from, Point to) {
                    lines.push_back({from.x, from.y, from.z, to.x, to.y, to.z});
                });
            }
        }
        return py::make_tuple(rows(std::move(triangles)), rows(std::move(lines)), rows(std::move(caps)), rows(std::move(strokes)));
    }
};

class Scene {
    std::vector<Point> points;
    std::vector<Face> faces;
    std::vector<Edge> edges;
    std::vector<Segment> curves;
    std::vector<MeshStroke> clipped_strokes;
    std::vector<Cap> volume_caps;
    size_t object_count;

public:
    Scene(const std::vector<ObjectGeometry>& objects, const std::vector<bool>& clipped_objects)
        : object_count(objects.size()) {
        if (clipped_objects.size() != object_count || object_count > size_t(std::numeric_limits<int>::max()))
            throw std::invalid_argument("Unexpected object count in model geometry.");
        std::array<size_t, 4> counts{};
        for (const auto& object : objects) {
            const std::array<py::ssize_t, 4> corners{3, 2, 3, 4};
            for (size_t i = 0; i < corners.size(); ++i) {
                const auto& coordinates = object[i];
                if (coordinates.ndim() != 3 || coordinates.shape(1) != corners[i] || coordinates.shape(2) != 3)
                    throw std::invalid_argument("Unexpected shape for model geometry.");
                counts[i] += coordinates.shape(0);
            }
        }
        if (counts[0] > size_t(std::numeric_limits<uint32_t>::max() / 3))
            throw std::invalid_argument("The model exceeds the native geometry index range.");
        py::gil_scoped_release release;
        points.reserve(counts[0]);
        faces.reserve(counts[0]);
        curves.reserve(counts[1]);
        volume_caps.reserve(counts[2]);
        clipped_strokes.reserve(counts[3]);
        {
            std::unordered_map<PointKey, uint32_t, PointHash> vertices;
            vertices.reserve(counts[0]);
            for (size_t id = 0; id < object_count; ++id) {
                const int object = static_cast<int>(id);
                const auto mesh = objects[id][0].unchecked<3>();
                for (py::ssize_t i = 0; i < mesh.shape(0); ++i) {
                    std::array<uint32_t, 3> corners{};
                    for (unsigned j = 0; j < corners.size(); ++j) {
                        const Point point{mesh(i, j, 0), mesh(i, j, 1), mesh(i, j, 2)};
                        const auto [at, inserted] = vertices.try_emplace(PointKey(point), uint32_t(points.size()));
                        if (inserted) points.push_back(point);
                        corners[j] = at->second;
                    }
                    const auto a = points[corners[0]], b = points[corners[1]], c = points[corners[2]];
                    const auto normal = (b - a).cross(c - a).unit();
                    if (normal.dot(normal) < epsilon) continue;
                    faces.push_back({corners, normal, object});
                }
            }
        }
        {
            // Release the vertex welding table before allocating the edge adjacency table.
            size_t uncut = 0;
            for (const auto& face : faces) uncut += !clipped_objects[face.object];
            edges.reserve(uncut * 3 / 2);
            EdgeLookup adjacency(edges);
            adjacency.reserve(uncut * 3 / 2);
            for (size_t i = 0; i < faces.size(); ++i) {
                const auto& face = faces[i];
                // Clipped triangles supply surfaces for depth and fill; their seams are not strokes.
                if (clipped_objects[face.object]) continue;
                const auto& corners = face.points;
                for (unsigned j = 0; j < corners.size(); ++j) {
                    const auto [low, high] = std::minmax(corners[j], corners[(j + 1) % corners.size()]);
                    adjacency.add(low, high, static_cast<int>(i));
                }
            }
        }
        auto read = [](const auto& values, py::ssize_t i, py::ssize_t corner) {
            return Point{values(i, corner, 0), values(i, corner, 1), values(i, corner, 2)};
        };
        for (size_t id = 0; id < object_count; ++id) {
            const int object = static_cast<int>(id);
            const auto wire = objects[id][1].unchecked<3>();
            const auto caps = objects[id][2].unchecked<3>();
            const auto strokes = objects[id][3].unchecked<3>();
            for (py::ssize_t i = 0; i < wire.shape(0); ++i)
                curves.push_back({read(wire, i, 0), read(wire, i, 1), object});
            for (py::ssize_t i = 0; i < caps.shape(0); ++i)
                volume_caps.push_back({{read(caps, i, 0), read(caps, i, 1), read(caps, i, 2)}, object});
            for (py::ssize_t i = 0; i < strokes.shape(0); ++i)
                clipped_strokes.push_back({read(strokes, i, 0), read(strokes, i, 1),
                                            read(strokes, i, 2), read(strokes, i, 3), object});
        }
    }

    py::array_t<double> object_wire(int object) const {
        std::vector<const Edge*> wire, features;
        std::vector<Line> preview;
        {
            py::gil_scoped_release release;
            for (const auto& edge : edges) {
                const auto& first = faces[edge.first];
                const auto* second = edge.second >= 0 ? &faces[edge.second] : nullptr;
                if (first.object != object && (!second || second->object != object)) continue;
                wire.push_back(&edge);
                if (!second || first.object != second->object || std::abs(first.normal.dot(second->normal)) < .9986)
                    features.push_back(&edge);
            }
            const auto& paths = features.empty() ? wire : features;
            const size_t count = std::min<size_t>(paths.size(), 2000);
            preview.reserve(count);
            for (size_t i = 0; i < count; ++i) {
                const auto& edge = *paths[i * paths.size() / count];
                const auto a = points[edge.a], b = points[edge.b];
                preview.push_back({a.x, a.y, a.z, b.x, b.y, b.z});
            }
        }
        return rows(std::move(preview));
    }

    py::object pick(std::array<double, 3> point, std::array<double, 3> direction,
                    const std::vector<int>& styles, const std::vector<std::array<double, 4>>& planes) const {
        if (styles.size() != object_count) throw std::invalid_argument("Missing object visibility for picking.");
        const Point from{point[0], point[1], point[2]}, toward{direction[0], direction[1], direction[2]};
        double nearest = -std::numeric_limits<double>::infinity();
        {
            py::gil_scoped_release release;
            for (const auto& face : faces) {
                if (!styles[face.object]) continue;
                const auto a = points[face.points[0]], b = points[face.points[1]], c = points[face.points[2]];
                const auto u = b - a, v = c - a;
                const auto p = toward.cross(v);
                const double determinant = u.dot(p);
                if (std::abs(determinant) <= epsilon) continue;
                const auto difference = from - a;
                const double alpha = difference.dot(p) / determinant;
                if (alpha < 0 || alpha > 1) continue;
                const auto q = difference.cross(u);
                const double beta = toward.dot(q) / determinant;
                if (beta < 0 || alpha + beta > 1) continue;
                const double distance = v.dot(q) / determinant;
                if (distance <= nearest) continue;
                const auto hit = from + toward * distance;
                if (std::any_of(planes.begin(), planes.end(), [&](const auto& plane) {
                    return hit.dot({plane[0], plane[1], plane[2]}) > plane[3] + epsilon;
                })) continue;
                nearest = distance;
            }
        }
        if (!std::isfinite(nearest)) return py::none();
        const auto hit = from + toward * nearest;
        return py::make_tuple(hit.x, hit.y, hit.z);
    }

    py::dict render(double azimuth, double elevation, double width, double height, double requested_scale,
                    const std::vector<std::array<double, 4>>& planes, const std::vector<int>& styles,
                    std::array<double, 3> target, double captured_height, double shift_x, double shift_y,
                    bool ground, bool centered, bool outlines, bool fills,
                    const std::vector<std::array<int, 2>>& cad_complete,
                    const std::vector<std::array<double, 8>>& cad_edges,
                    const std::vector<int>& analytic_objects, bool detail_depth,
                    const std::array<double, 7>& perspective,
                    const std::vector<std::array<double, 13>>& spatial_curves) const {
        if (styles.size() != object_count || !std::isfinite(azimuth) || !std::isfinite(elevation) ||
            !std::isfinite(width) || !std::isfinite(height) || width < 25 || height < 25 ||
            width > 1220 || height > 1220 || planes.size() > 80)
            throw std::invalid_argument("Unsupported drawing size or settings.");
        const Camera camera(azimuth, elevation);
        std::vector<Plane> clips;
        for (const auto& p : planes) clips.push_back({{p[0], p[1], p[2]}, p[3]});
        std::vector<uint8_t> exact(object_count * planes.size());
        for (const auto& cut : cad_complete)
            if (cut[0] >= 0 && size_t(cut[0]) < planes.size() && cut[1] >= 0 && size_t(cut[1]) < object_count)
                exact[cut[0] * object_count + cut[1]] = 1;
        std::vector<uint8_t> analytic(object_count);
        for (int id : analytic_objects)
            if (id >= 0 && size_t(id) < object_count) analytic[id] = 1;
        std::vector<Line> ink;
        std::vector<std::array<double, 6>> cuts;
        std::vector<std::array<double, 8>> fill;
        std::vector<std::array<double, 8>> depth_curves;
        std::vector<std::array<double, 6>> cut_surfaces;
        std::array<double, 3> mapping{};
        std::array<double, 4> perspective_mapping{};
        double denominator = requested_scale, near = -std::numeric_limits<double>::infinity();
        double far = -near;
        {
            py::gil_scoped_release release;
            std::vector<Point> projected;
            projected.reserve(points.size());
            for (Point point : points) projected.push_back(camera.project(point));
            double xmin = far, ymin = far, xmax = near, ymax = near;
            auto bound = [&](Point p) {
                xmin = std::min(xmin, p.x); xmax = std::max(xmax, p.x);
                ymin = std::min(ymin, p.y); ymax = std::max(ymax, p.y);
                near = std::max(near, p.z); far = std::min(far, p.z);
            };
            std::vector<Plane> projected_clips;
            for (const auto& p : clips) projected_clips.push_back({camera.project(p.normal), p.level});
            Polygon polygon, spare;
            polygon.reserve(3 + clips.size());
            spare.reserve(3 + clips.size());
            auto cropped = [&](const Face& face) -> const Polygon& {
                polygon.assign({projected[face.points[0]], projected[face.points[1]], projected[face.points[2]]});
                for (const auto& clip : projected_clips) {
                    if (polygon.empty()) break;
                    if (std::any_of(polygon.begin(), polygon.end(), [&](Point p) { return clip.distance(p) > epsilon; }))
                        trim_polygon(polygon, spare, clip);
                }
                return polygon;
            };
            auto clip_line = [&](Point& a, Point& b) {
                for (const auto& clip : projected_clips) if (!trim_line(a, b, clip)) return false;
                return true;
            };
            size_t depth_faces = 0, fill_faces = 0;
            for (const auto& face : faces) {
                if (!styles[face.object]) continue;
                const auto& corners = cropped(face);
                for (Point point : corners) bound(point);
                if (corners.size() >= 3) {
                    if (styles[face.object] == 1) depth_faces += corners.size() - 2;
                    if (fills) fill_faces += corners.size() - 2;
                }
            }
            for (const auto& curve : curves) if (styles[curve.object]) {
                auto a = camera.project(curve.a), b = camera.project(curve.b);
                if (clip_line(a, b)) { bound(a); bound(b); }
            }
            for (const auto& stroke : clipped_strokes) if (styles[stroke.object]) {
                auto a = camera.project(stroke.a), b = camera.project(stroke.b);
                if (clip_line(a, b)) { bound(a); bound(b); }
            }
            const double margin = 8;
            if (xmin <= xmax && ymin <= ymax) {
                auto aim = camera.project({target[0], target[1], target[2]});
                const double content_height = height - 3 * margin;
                const double fit = std::max((xmax - xmin) / (width - 2 * margin), (ymax - ymin) / content_height);
                if (!(denominator > 0)) {
                    const double limits = captured_height > epsilon ? 2 * captured_height / content_height : fit;
                    denominator = std::max(1.0, std::ceil(1000 * limits));
                }
                const double scale = 1000 / denominator;
                if (centered || captured_height <= epsilon) aim = {(xmin + xmax) / 2, (ymin + ymax) / 2, 0};
                const double origin_x = width / 2 - aim.x * scale + shift_x;
                const double origin_y = (ground ? height - 3 * margin - ymax * scale : (height - margin) / 2 - aim.y * scale) + shift_y;
                const bool captured_eye = perspective[6] > perspective[1] + epsilon;
                const double focal_distance = captured_eye ? perspective[6] - perspective[1]
                    : (width - 2 * margin) * perspective[0] * std::max(fit, .001) / 36;
                const double pivot_x = captured_eye ? perspective[4] : (width * perspective[2] - origin_x) / scale;
                const double pivot_y = captured_eye ? perspective[5] : (height * perspective[3] - origin_y) / scale;
                const Page page{width, height, scale, origin_x, origin_y, focal_distance, perspective[1], pivot_x, pivot_y};
                mapping = {page.origin_x, page.origin_y, page.scale};
                perspective_mapping = {page.focal_distance, page.cut_depth, page.pivot_x, page.pivot_y};
                // Exact CAD edges need a mesh-only visibility test. Both tests use the same
                // projected faces and bins, with independent nearest-face samples.
                Depth depth(width, height, detail_depth, !spatial_curves.empty());
                depth.reserve_surfaces(depth_faces);
                fill.reserve(fill_faces);
                for (const auto& face : faces) {
                    if (!styles[face.object]) continue;
                    const auto& p = cropped(face);
                    if (p.size() >= 3) {
                        const auto a = page.map(p[0]);
                        for (size_t j = 2; j < p.size(); ++j) {
                            const auto b = page.map(p[j - 1]), c = page.map(p[j]);
                            if (styles[face.object] == 1) depth.triangle(a, b, c, analytic[face.object]);
                            if (fills) fill.push_back({a.x, a.y, b.x, b.y, c.x, c.y, (a.z + b.z + c.z) / 3,
                                                      double(face.object)});
                        }
                    }
                    for (size_t index = 0; index < projected_clips.size(); ++index) {
                        if (exact[index * object_count + face.object]) continue;
                        const auto& cut = projected_clips[index];
                        const Point corner[] = {projected[face.points[0]], projected[face.points[1]], projected[face.points[2]]};
                        const double d[] = {cut.distance(corner[0]), cut.distance(corner[1]), cut.distance(corner[2])};
                        if (*std::min_element(d, d + 3) >= -epsilon || *std::max_element(d, d + 3) <= epsilon) continue;
                        std::array<Point, 3> section{};
                        int count = 0;
                        for (int i = 0; i < 3; ++i) {
                            const int j = (i + 1) % 3;
                            if (std::abs(d[i]) <= epsilon) section[count++] = corner[i];
                            else if ((d[i] < -epsilon && d[j] > epsilon) || (d[j] < -epsilon && d[i] > epsilon))
                                section[count++] = crossing(corner[i], corner[j], d[i], d[j]);
                        }
                        if (count == 2 && clip_line(section[0], section[1])) {
                            const auto a = page.map(section[0]), b = page.map(section[1]);
                            cuts.push_back({a.x, a.y, b.x, b.y, double(index), double(face.object)});
                        }
                    }
                }
                for (const auto& line : cad_edges) {
                    auto a = camera.project({line[0], line[1], line[2]});
                    auto b = camera.project({line[3], line[4], line[5]});
                    if (clip_line(a, b)) {
                        a = page.map(a);
                        b = page.map(b);
                        cuts.push_back({a.x, a.y, b.x, b.y, line[6], line[7]});
                    }
                }
                const std::array<Plane, 4> crop{{{{-1, 0, 0}, -margin}, {{1, 0, 0}, width - margin},
                                                {{0, -1, 0}, -margin}, {{0, 1, 0}, height - 2 * margin}}};
                // Raster visibility selects the front portions of the clipping faces. Keep
                // the result as polygons so a cut fill or hatch exports as editable vectors.
                auto append_cut = [&](auto&& self, Point a, Point b, Point c, int level) -> void {
                    const auto midpoint = (a + b + c) * (1.0 / 3);
                    const bool center = depth.visible_at(midpoint);
                    const int visible = int(center) + int(depth.visible_at(a)) +
                        int(depth.visible_at(b)) + int(depth.visible_at(c));
                    if (visible == 4 || (level == 3 && center)) {
                        cut_surfaces.push_back({a.x, a.y, b.x, b.y, c.x, c.y});
                    } else if (visible > 0 && level < 3) {
                        const auto ab = (a + b) * .5, bc = (b + c) * .5, ca = (c + a) * .5;
                        self(self, a, ab, ca, level + 1);
                        self(self, ab, b, bc, level + 1);
                        self(self, ca, bc, c, level + 1);
                        self(self, ab, bc, ca, level + 1);
                    }
                };
                for (const auto& cap : volume_caps) {
                    if (styles[cap.object] != 1) continue;
                    polygon.clear();
                    for (const auto point : cap.points) polygon.push_back(camera.project(point));
                    for (const auto& clip : projected_clips) {
                        if (polygon.empty()) break;
                        if (std::any_of(polygon.begin(), polygon.end(), [&](Point p) { return clip.distance(p) > epsilon; }))
                            trim_polygon(polygon, spare, clip);
                    }
                    for (auto& point : polygon) point = page.map(point);
                    for (const auto& side : crop) {
                        if (polygon.empty()) break;
                        if (std::any_of(polygon.begin(), polygon.end(), [&](Point p) { return side.distance(p) > epsilon; }))
                            trim_polygon(polygon, spare, side);
                    }
                    for (size_t j = 2; j < polygon.size(); ++j)
                        append_cut(append_cut, polygon[0], polygon[j - 1], polygon[j], 0);
                }
                auto emit = [&](Point a, Point b, int object, std::vector<Line>& target_ink, bool mesh_only = false) {
                    if (!clip_line(a, b)) return;
                    a = page.map(a); b = page.map(b);
                    for (const auto& side : crop) if (!trim_line(a, b, side)) return;
                    depth.mark_visible(a, b, object, target_ink, mesh_only);
                };
                for (const auto& edge : edges) {
                    const auto& first = faces[edge.first];
                    const Face* a = styles[first.object] ? &first : nullptr;
                    const Face* b = edge.second >= 0 && styles[faces[edge.second].object] ? &faces[edge.second] : nullptr;
                    if (!a && !b) continue;
                    if ((!a || analytic[a->object]) && (!b || analytic[b->object])) continue;
                    if (a && b && a->object == b->object && std::abs(a->normal.dot(b->normal)) > 0.9986 &&
                        !(outlines && a->normal.dot(camera.back) * b->normal.dot(camera.back) < 0)) continue;
                    emit(projected[edge.a], projected[edge.b], a ? a->object : b->object, ink);
                }
                for (const auto& curve : curves) if (styles[curve.object])
                    emit(camera.project(curve.a), camera.project(curve.b), curve.object, ink);
                for (const auto& stroke : clipped_strokes) {
                    if (!styles[stroke.object]) continue;
                    if (stroke.first.dot(stroke.first) > 0 &&
                        (!outlines || stroke.first.dot(camera.back) * stroke.second.dot(camera.back) >= 0)) continue;
                    emit(camera.project(stroke.a), camera.project(stroke.b), stroke.object, ink);
                }
                std::vector<Line> visible;
                for (const auto& curve : spatial_curves) {
                    const Point a = camera.project({curve[0], curve[1], curve[2]});
                    const Point b = camera.project({curve[3], curve[4], curve[5]});
                    const Point c = camera.project({curve[6], curve[7], curve[8]});
                    const Point d = camera.project({curve[9], curve[10], curve[11]});
                    const auto p0 = page.map(a), p1 = page.map(b), p2 = page.map(c), p3 = page.map(d);
                    visible.clear();
                    const auto bow1 = p1 - (p0 * (2.0 / 3) + p3 * (1.0 / 3));
                    const auto bow2 = p2 - (p0 * (1.0 / 3) + p3 * (2.0 / 3));
                    const int steps = std::clamp(static_cast<int>(std::ceil(std::sqrt(
                        40 * std::max(std::hypot(bow1.x, bow1.y), std::hypot(bow2.x, bow2.y))))), 1, 128);
                    Point start = a;
                    bool full = true;
                    for (int step = 1; step <= steps; ++step) {
                        const double t = double(step) / steps, s = 1 - t;
                        const auto end = a * (s * s * s) + b * (3 * s * s * t) + c * (3 * s * t * t) + d * (t * t * t);
                        const auto first = page.map(start), last = page.map(end);
                        const auto before = visible.size();
                        emit(start, end, int(curve[12]), visible, true);
                        full = full && visible.size() == before + 1 &&
                            std::hypot(visible.back()[0] - first.x, visible.back()[1] - first.y) < epsilon &&
                            std::hypot(visible.back()[2] - last.x, visible.back()[3] - last.y) < epsilon;
                        start = end;
                    }
                    if (full) {
                        depth_curves.push_back({p0.x, p0.y, p1.x, p1.y, p2.x, p2.y, p3.x, p3.y});
                    } else {
                        ink.insert(ink.end(), visible.begin(), visible.end());
                    }
                }
                if (fills) std::stable_sort(fill.begin(), fill.end(), [](const auto& a, const auto& b) { return a[6] < b[6]; });
            } else {
                near = far = 0;
                denominator = std::max(1.0, denominator);
            }
        }
        py::dict result;
        result["ink"] = rows(std::move(ink));
        result["cuts"] = rows(std::move(cuts));
        result["fills"] = rows(std::move(fill));
        result["denominator"] = denominator;
        result["near"] = near;
        result["far"] = far;
        result["mapping"] = mapping;
        result["perspectiveMapping"] = perspective_mapping;
        result["depthCurves"] = rows(std::move(depth_curves));
        result["cutSurfaces"] = rows(std::move(cut_surfaces));
        return result;
    }
};
} // namespace

PYBIND11_MODULE(_drawing_engine, module) {
    module.doc() = "Compiled Drawing Studio desktop geometry engine";
    py::class_<MeshClip>(module, "MeshClip")
        .def(py::init<const CoordinateArray&>())
        .def("apply", &MeshClip::apply);
    py::class_<Scene>(module, "Scene")
        .def(py::init<const std::vector<ObjectGeometry>&, const std::vector<bool>&>())
        .def("render", &Scene::render)
        .def("object_wire", &Scene::object_wire)
        .def("pick", &Scene::pick);
}
