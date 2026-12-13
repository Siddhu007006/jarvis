// Isolated forward-kinematics experiment. Inputs use the UES xyzw convention.
#include <cmath>
#include <cstddef>

struct Q { double x, y, z, w; };
static Q mul(Q a, Q b) {
    return {a.w*b.x+a.x*b.w+a.y*b.z-a.z*b.y,
            a.w*b.y-a.x*b.z+a.y*b.w+a.z*b.x,
            a.w*b.z+a.x*b.y-a.y*b.x+a.z*b.w,
            a.w*b.w-a.x*b.x-a.y*b.y-a.z*b.z};
}

// Returns an error for malformed topology or non-unit local quaternions.
// Output is invalid on failure and must be discarded by the caller.
extern "C" __declspec(dllexport) int ues_fk(const int* parent, const double* local,
                                           double* output, std::size_t count) {
    if (!parent || !local || !output || count == 0 || count > 4096) return 1;
    for (std::size_t n=0; n<count; ++n) {
        const double* l=local+n*7;
        double* o=output+n*7;
        for (int j=0; j<7; ++j) if (!std::isfinite(l[j])) return 2;
        const double norm=std::sqrt(l[3]*l[3]+l[4]*l[4]+l[5]*l[5]+l[6]*l[6]);
        if (std::abs(norm-1.)>2e-5) return 3;
        if (parent[n] < -1 || parent[n] >= static_cast<int>(n) || (n && parent[n] == -1)) return 4;
        Q child={l[3]/norm,l[4]/norm,l[5]/norm,l[6]/norm};
        if (parent[n] == -1) {
            for (int j=0;j<3;++j) o[j]=l[j];
            o[3]=child.x; o[4]=child.y; o[5]=child.z; o[6]=child.w;
            continue;
        }
        const double* p=output+parent[n]*7;
        Q pq={p[3],p[4],p[5],p[6]};
        Q pos=mul(mul(pq,{l[0],l[1],l[2],0.}),{-pq.x,-pq.y,-pq.z,pq.w});
        o[0]=p[0]+pos.x; o[1]=p[1]+pos.y; o[2]=p[2]+pos.z;
        Q q=mul(pq,child);
        const double qnorm=std::sqrt(q.x*q.x+q.y*q.y+q.z*q.z+q.w*q.w);
        if (!std::isfinite(qnorm) || std::abs(qnorm-1.)>2e-5) return 5;
        o[3]=q.x/qnorm; o[4]=q.y/qnorm; o[5]=q.z/qnorm; o[6]=q.w/qnorm;
    }
    return 0;
}
