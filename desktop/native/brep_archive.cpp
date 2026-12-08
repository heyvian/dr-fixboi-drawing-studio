// Read the original B-rep control nets and UV boundary curves from openNURBS.
#include "opennurbs.h"
#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace py = pybind11;
using namespace pybind11::literals;

namespace {
py::dict nurbs_curve(const ON_BrepTrim& trim, const ON_BrepFace& face, int representation) {
    ON_NurbsCurve curve;
    if (representation == 1 && trim.GetNurbForm(curve)) {
        curve.ClampEnd(2);
        py::list poles, weights, knots;
        for (int i = 0; i < curve.CVCount(); ++i) {
            ON_3dPoint point;
            curve.GetCV(i, point);
            poles.append(py::make_tuple(point.x, point.y));
            weights.append(curve.Weight(i));
        }
        knots.append(curve.Knot(0));
        for (int i = 0; i < curve.KnotCount(); ++i) knots.append(curve.Knot(i));
        knots.append(curve.Knot(curve.KnotCount() - 1));
        return py::dict("poles"_a=poles, "weights"_a=weights, "knots"_a=knots, "degree"_a=curve.Degree());
    }

    // Analytic surfaces can have a different parameterization after conversion to
    // rational splines. Transform the trim into that parameter space before use.
    py::list samples;
    const auto domain = trim.Domain();
    const int segments = (std::min)(1024, (std::max)(64, trim.SpanCount() * 32));
    for (int i = 0; i <= segments; ++i) {
        const auto point = trim.PointAt(domain.ParameterAt(double(i) / segments));
        double u = point.x, v = point.y;
        if (representation == 2 && !face.GetNurbFormParameterFromSurfaceParameter(point.x, point.y, &u, &v))
            throw std::runtime_error("A trimmed face uses a surface parameterization that cannot be converted.");
        samples.append(py::make_tuple(u, v));
    }
    return py::dict("samples"_a=samples);
}

py::list surfaces(const py::bytes& archive, int version, unsigned int on_version) {
    const std::string buffer = archive;
    ON_Read3dmBufferArchive reader(buffer.size(), buffer.data(), false, version, on_version);
    ON_Object* raw = nullptr;
    const auto status = reader.ReadObject(&raw);
    std::unique_ptr<ON_Object> object(raw);
    const auto* brep = status == 1 ? ON_Brep::Cast(object.get()) : nullptr;
    if (!brep) throw std::runtime_error("Could not decode the Rhino B-rep.");

    py::list result;
    if (brep->m_F.Count() == 1 && brep->IsSolid()) {
        ON_Sphere sphere;
        if (brep->m_F[0].IsSphere(&sphere, 1e-8)) {
            const auto center = sphere.Center();
            result.append(py::dict("sphere"_a=py::make_tuple(center.x, center.y, center.z, sphere.Radius())));
            return result;
        }
    }
    for (int face_index = 0; face_index < brep->m_F.Count(); ++face_index) {
        const auto& face = brep->m_F[face_index];
        ON_NurbsSurface surface;
        const int representation = face.GetNurbForm(surface);
        if (!representation) throw std::runtime_error("A Rhino face has no NURBS representation.");
        surface.ClampEnd(0, 2);
        surface.ClampEnd(1, 2);
        py::list poles, weights, knots, degrees, loops;
        for (int u = 0; u < surface.CVCount(0); ++u) {
            py::list row, row_weights;
            for (int v = 0; v < surface.CVCount(1); ++v) {
                ON_3dPoint point;
                surface.GetCV(u, v, point);
                row.append(py::make_tuple(point.x, point.y, point.z));
                row_weights.append(surface.Weight(u, v));
            }
            poles.append(row);
            weights.append(row_weights);
        }
        for (int direction = 0; direction < 2; ++direction) {
            py::list axis;
            axis.append(surface.Knot(direction, 0));
            for (int i = 0; i < surface.KnotCount(direction); ++i) axis.append(surface.Knot(direction, i));
            axis.append(surface.Knot(direction, surface.KnotCount(direction) - 1));
            knots.append(axis);
            degrees.append(surface.Degree(direction));
        }
        for (int i = 0; i < face.m_li.Count(); ++i) {
            const auto& loop = brep->m_L[face.m_li[i]];
            if (loop.m_type != ON_BrepLoop::outer && loop.m_type != ON_BrepLoop::inner) continue;
            py::list trims;
            for (int j = 0; j < loop.m_ti.Count(); ++j)
                trims.append(nurbs_curve(brep->m_T[loop.m_ti[j]], face, representation));
            loops.append(py::dict("outer"_a=(loop.m_type == ON_BrepLoop::outer), "trims"_a=trims));
        }
        result.append(py::dict("poles"_a=poles, "weights"_a=weights, "knots"_a=knots, "degrees"_a=degrees,
                               "loops"_a=loops, "reversed"_a=face.m_bRev));
    }
    return result;
}

std::string id(ON_UUID uuid) {
    char value[37];
    ON_UuidToString(uuid, value);
    return value;
}

// Large Rhino exports often contain only meshes. Read their vertex and face buffers in
// one native pass instead of creating a Python object for each coordinate and triangle.
py::object meshes_only(const py::bytes& archive) {
    char* content = nullptr;
    Py_ssize_t length = 0;
    if (PyBytes_AsStringAndSize(archive.ptr(), &content, &length) != 0)
        throw py::error_already_set();
    ON_Read3dmBufferArchive reader(size_t(length), content, false, 0, 0);
    ONX_Model model;
    struct Item {
        const ON_Mesh* mesh;
        const ON_3dmObjectAttributes* attributes;
        py::ssize_t count;
    };
    std::vector<Item> items;
    py::ssize_t triangle_count = 0;
    {
        py::gil_scoped_release release;
        if (model.Read(reader)) {
            ONX_ModelComponentIterator iterator(model, ON_ModelComponent::Type::ModelGeometry);
            for (auto component = iterator.FirstComponent(); component; component = iterator.NextComponent()) {
                const auto* object = ON_ModelGeometryComponent::Cast(component);
                const auto* attributes = object ? object->Attributes(nullptr) : nullptr;
                if (!attributes || !attributes->IsVisible()) continue;
                const auto* mesh = ON_Mesh::Cast(object->Geometry(nullptr));
                if (!mesh || attributes->Mode() == ON::idef_object ||
                    attributes->ColorSource() != ON::color_from_layer ||
                    attributes->MaterialSource() != ON::material_from_layer) {
                    items.clear();
                    break;
                }
                const auto* layer = ON_Layer::Cast(model.LayerFromIndex(attributes->m_layer_index).ModelComponent());
                if (layer && layer->RenderMaterialIndex() >= 0) {
                    items.clear();
                    break;
                }
                bool visible = true;
                for (unsigned depth = 0; layer && depth < 32; ++depth) {
                    visible = visible && layer->IsVisible();
                    layer = ON_Layer::Cast(model.LayerFromId(layer->ParentLayerId()).ModelComponent());
                }
                if (!visible || !mesh->m_F.Count()) continue;
                const py::ssize_t count = mesh->m_F.Count() + mesh->QuadCount();
                items.push_back({mesh, attributes, count});
                triangle_count += count;
            }
        }
    }
    if (items.empty()) return py::none();
    py::array_t<double> triangles({triangle_count, py::ssize_t(3), py::ssize_t(3)});
    auto buffer = triangles.mutable_unchecked<3>();
    py::ssize_t triangle = 0;
    {
        py::gil_scoped_release release;
        for (const auto& item : items) {
            auto emit = [&](int a, int b, int c) {
                const int vertices[] = {a, b, c};
                for (int v = 0; v < 3; ++v) {
                    const auto point = item.mesh->Vertex(vertices[v]);
                    buffer(triangle, v, 0) = point.x;
                    buffer(triangle, v, 1) = point.y;
                    buffer(triangle, v, 2) = point.z;
                }
                ++triangle;
            };
            for (int index = 0; index < item.mesh->m_F.Count(); ++index) {
                const auto& face = item.mesh->m_F[index];
                emit(face.vi[0], face.vi[1], face.vi[2]);
                if (face.IsQuad()) emit(face.vi[0], face.vi[2], face.vi[3]);
            }
        }
    }
    py::list objects, layers;
    for (const auto& item : items) {
        const auto* attributes = item.attributes;
        objects.append(py::make_tuple(item.count, attributes->m_layer_index, id(attributes->m_uuid),
                                     ON_String(attributes->m_name).Array()));
    }
    ONX_ModelComponentIterator iterator(model, ON_ModelComponent::Type::Layer);
    for (auto component = iterator.FirstComponent(); component; component = iterator.NextComponent()) {
        const auto* layer = ON_Layer::Cast(component);
        if (!layer) continue;
        std::string path = ON_String(layer->Name()).Array();
        auto parent = layer->ParentLayerId();
        for (unsigned depth = 0; ON_UuidCompare(parent, ON_nil_uuid) != 0 && depth < 32; ++depth) {
            const auto* above = ON_Layer::Cast(model.LayerFromId(parent).ModelComponent());
            if (!above) break;
            path = std::string(ON_String(above->Name()).Array()) + "::" + path;
            parent = above->ParentLayerId();
        }
        const auto color = layer->Color();
        layers.append(py::make_tuple(layer->Index(), id(layer->Id()), path,
                                    py::make_tuple(color.Red(), color.Green(), color.Blue()), layer->PlotWeight()));
    }
    return py::dict("triangles"_a=triangles, "objects"_a=objects, "layers"_a=layers,
                    "units"_a=static_cast<int>(model.m_settings.m_ModelUnitsAndTolerances.m_unit_system.UnitSystem()));
}
} // namespace

PYBIND11_MODULE(_brep_archive, module) {
    ON::Begin();
    module.def("surfaces", &surfaces);
    module.def("meshes_only", &meshes_only);
}
