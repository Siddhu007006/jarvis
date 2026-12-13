// Experimental persistent canonical FK state. Not a UES pose authority.
#include <cmath>
#include <cstddef>
#include <new>
#include <vector>

extern "C" int ues_fk(const int*, const double*, double*, std::size_t);

struct PersistentFK {
    std::vector<int> parents;
    std::vector<double> rest, local, pose, scratch;
};

extern "C" __declspec(dllexport) void* ues_state_create(const int* parents,
                                                         const double* rest,
                                                         std::size_t count) {
    if (!parents || !rest || count == 0 || count > 4096) return nullptr;
    try {
        auto* s = new PersistentFK;
        try {
            s->parents.assign(parents, parents + count);
            s->rest.assign(rest, rest + 7*count);
            s->local = s->rest;
            s->pose.resize(7*count);
            s->scratch.resize(7*count);
            if (ues_fk(s->parents.data(), s->rest.data(), s->pose.data(), count)) {
                delete s; return nullptr;
            }
        } catch (...) { delete s; throw; }
        return s;
    } catch (...) { return nullptr; }
}

// One batch of joint deltas. A failure leaves the previous published pose intact.
extern "C" __declspec(dllexport) int ues_state_update(void* state, const int* indices,
                                                       const double* deltas, std::size_t count) {
    if (!state || (count && (!indices || !deltas))) return 1;
    auto& s = *static_cast<PersistentFK*>(state);
    if (count > s.parents.size()) return 2;
    s.local = s.rest;
    int previous = -1;
    for (std::size_t i=0; i<count; ++i) {
        const int index = indices[i];
        if (index <= previous || index < 0 || index >= static_cast<int>(s.parents.size())) return 3;
        previous = index;
        const double* d = deltas + 4*i;
        for (int k=0; k<4; ++k) if (!std::isfinite(d[k])) return 4;
        const double norm=std::sqrt(d[0]*d[0]+d[1]*d[1]+d[2]*d[2]+d[3]*d[3]);
        if (std::abs(norm-1.)>2e-5) return 5;
        const double x=d[0]/norm, y=d[1]/norm, z=d[2]/norm, w=d[3]/norm;
        double* q=s.local.data()+7*index+3;
        const double a=q[0], b=q[1], c=q[2], e=q[3];
        q[0]=e*x+a*w+b*z-c*y; q[1]=e*y-a*z+b*w+c*x;
        q[2]=e*z+a*y-b*x+c*w; q[3]=e*w-a*x-b*y-c*z;
    }
    int rc=ues_fk(s.parents.data(), s.local.data(), s.scratch.data(), s.parents.size());
    if (rc) return 10+rc;
    s.pose.swap(s.scratch);
    return 0;
}

// Pointer remains valid only until the next update or destruction.
extern "C" __declspec(dllexport) const double* ues_state_pose(void* state) {
    return state ? static_cast<PersistentFK*>(state)->pose.data() : nullptr;
}
extern "C" __declspec(dllexport) void ues_state_destroy(void* state) {
    delete static_cast<PersistentFK*>(state);
}
