// Bounded speech-boundary detector equivalent to core.speech_input's NumPy path.
// Input is mono PCM16 little-endian at 16 kHz. No audio data is retained.
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <vector>

extern "C" __declspec(dllexport) int mk37_speech_bounds(
        const unsigned char* pcm, std::size_t bytes, int cue_frame, int* start, int* end) {
    if (!pcm || !start || !end || bytes == 0 || bytes > 384000 || bytes % 2 || cue_frame < 0) return -1;
    constexpr int width = 320;
    const std::size_t count = bytes / 2 / width;
    if (count < 4) return 0;
    try {
        std::vector<double> levels(count);
        for (std::size_t block=0; block<count; ++block) {
            double mean=0.;
            const std::size_t offset=block*width*2;
            for (int j=0; j<width; ++j) {
                unsigned raw=pcm[offset+2*j] | (static_cast<unsigned>(pcm[offset+2*j+1]) << 8);
                mean += raw >= 32768 ? static_cast<int>(raw)-65536 : static_cast<int>(raw);
            }
            mean /= width;
            double sum=0.;
            for (int j=0; j<width; ++j) {
                unsigned raw=pcm[offset+2*j] | (static_cast<unsigned>(pcm[offset+2*j+1]) << 8);
                double sample=raw >= 32768 ? static_cast<int>(raw)-65536 : static_cast<int>(raw);
                const double delta=sample-mean;
                sum += delta*delta;
            }
            levels[block]=std::sqrt(sum/width);
        }
        const int baseline_count=std::max(1, std::min(cue_frame/width-5, 28));
        const std::size_t baseline_size=std::min(count, static_cast<std::size_t>(baseline_count));
        std::vector<double> baseline(levels.begin(), levels.begin()+baseline_size);
        std::sort(baseline.begin(), baseline.end());
        auto percentile = [&](double p) {
            double index=(baseline.size()-1)*p;
            std::size_t lower=static_cast<std::size_t>(index);
            double fraction=index-lower;
            return baseline[lower]+(baseline[std::min(lower+1,baseline.size()-1)]-baseline[lower])*fraction;
        };
        const double floor=percentile(.25), upper=percentile(.80);
        const double limit=std::max({32., floor*1.32, floor+3*(upper-floor)+12.});
        const std::size_t search=static_cast<std::size_t>(std::max(0,cue_frame/width-15));
        if (search >= count || count-search < 3) return 0;
        std::size_t first=count, last=count;
        for (std::size_t i=search; i+2<count; ++i) {
            if (levels[i]>=limit && levels[i+1]>=limit && levels[i+2]>=limit) {
                if (first==count) first=i;
                last=i;
            }
        }
        if (first==count) return 0;
        *start=static_cast<int>(first*width);
        *end=static_cast<int>((last+3)*width);
        return 1;
    } catch (...) { return -2; }
}
