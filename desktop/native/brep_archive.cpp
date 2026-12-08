// Read the original B-rep control nets and UV boundary curves from openNURBS.
#include "opennurbs.h"
#include <pybind11/pybind11.h>
#include <memory>
#include <stdexcept>
#include <string>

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
} // namespace

PYBIND11_MODULE(_brep_archive, module) {
    ON::Begin();
    module.def("surfaces", &surfaces);
}
