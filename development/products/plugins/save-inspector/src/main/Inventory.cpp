#include "autotest/Inventory.h"
#include <Windows.h>
#include <bcrypt.h>
#include <algorithm>
#include <array>
#include <memory>

namespace autotest::cosave {
namespace {
struct Close {
    void operator()(HANDLE h) const { if (h != INVALID_HANDLE_VALUE) CloseHandle(h); }
};
struct ReleaseHash {
    void operator()(BCRYPT_HASH_HANDLE h) const { BCryptDestroyHash(h); }
};
class Reader {
    std::unique_ptr<void, Close> file_;
    std::unique_ptr<void, ReleaseHash> hash_;
    std::array<unsigned char, 65536> buffer_{};
    std::size_t pos_{}, end_{};
    void refill() {
        DWORD amount{};
        const auto n = static_cast<DWORD>(std::min<Size>(buffer_.size(), size - offset));
        if (!ReadFile(file_.get(), buffer_.data(), n, &amount, nullptr) || amount != n)
            throw Error("readFailed", offset);
        if (BCryptHashData(hash_.get(), buffer_.data(), n, 0) < 0) throw Error("hashFailed", offset);
        pos_ = 0;
        end_ = n;
    }
public:
    Size offset{}, size{};
    explicit Reader(const std::filesystem::path& p)
        : file_(CreateFileW(p.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                           FILE_FLAG_SEQUENTIAL_SCAN, nullptr)) {
        if (file_.get() == INVALID_HANDLE_VALUE) throw Error("openFailed", 0);
        LARGE_INTEGER length{};
        if (GetFileType(file_.get()) != FILE_TYPE_DISK || !GetFileSizeEx(file_.get(), &length) ||
            length.QuadPart < 0) throw Error("sizeUnavailable", 0);
        size = static_cast<Size>(length.QuadPart);
        BCRYPT_HASH_HANDLE h{};
        if (BCryptCreateHash(BCRYPT_SHA256_ALG_HANDLE, &h, nullptr, 0, nullptr, 0, 0) < 0)
            throw Error("hashFailed", 0);
        hash_.reset(h);
    }
    void need(Size length, Size limit, const char* error) const {
        if (offset > limit || length > limit - offset) throw Error(error, offset);
    }
    // The enclosing header's complete size has already been checked.
    Id word() {
        Id result{};
        for (unsigned shift=0; shift<32; shift+=8) {
            if (pos_==end_) refill();
            result |= static_cast<Id>(buffer_[pos_++]) << shift;
            ++offset;
        }
        return result;
    }
    void skip(Size length) {
        while (length) {
            if (pos_==end_) refill();
            auto n = static_cast<std::size_t>(std::min<Size>(length, end_-pos_));
            offset += n;
            pos_ += n;
            length -= n;
        }
    }
    std::string digest() {
        std::array<unsigned char,32> bytes{};
        if (BCryptFinishHash(hash_.get(), bytes.data(), static_cast<ULONG>(bytes.size()), 0) < 0)
            throw Error("hashFailed", offset);
        std::string out;
        for (auto v : bytes) {
            constexpr char hex[]="0123456789abcdef";
            out += hex[v >> 4];
            out += hex[v & 15];
        }
        return out;
    }
};

template<class Map, class F> void both(const Map& left, const Map& right, F f) {
    auto a=left.begin(), b=right.begin();
    const typename Map::mapped_type absent{};
    while (a!=left.end() || b!=right.end()) {
        if (b==right.end() || (a!=left.end() && a->first < b->first)) {
            f(a->first,a->second,absent);
            ++a;
        } else if (a==left.end() || b->first < a->first) {
            f(b->first,absent,b->second);
            ++b;
        } else {
            f(a->first,a->second,b->second);
            ++a;
            ++b;
        }
    }
}
} // namespace

Inventory inspect(const std::filesystem::path& path) {
    Reader in(path);
    Inventory out;
    out.size = in.size;
    in.need(20, in.size, "truncatedFileHeader");
    if (in.word()!=0x45534b53U) throw Error("badSignature", 0);  // SKSE bytes
    out.format=in.word();
    if (out.format!=1) throw Error("unsupportedFormat", 4);
    out.skse=in.word();
    out.runtime=in.word();
    const auto blocks=in.word();
    if (blocks > (in.size-20)/12) throw Error("truncatedPluginHeaders",16);
    // Bound the number of distinct rows, never the amount of data in a record.
    // A damaged file must not be able to expand without limit into JSON.
    constexpr Size maxRows=65536;
    Size rows{};
    for (Id i=0; i<blocks; ++i) {
        in.need(12, in.size, "truncatedPluginHeader");
        const Id id=in.word(), count=in.word(), length=in.word();
        in.need(length, in.size, "truncatedPluginData");
        if (count > length/12) throw Error("invalidRecordCount",in.offset-8);
        const Size limit=in.offset+length;
        auto [where, fresh]=out.plugins.try_emplace(id);
        if (fresh && ++rows>maxRows) throw Error("tooManyGroups",in.offset-12);
        auto& plugin=where->second;
        ++out.totals.blocks;
        ++plugin.totals.blocks;
        for (Id j=0; j<count; ++j) {
            in.need(12, limit, "truncatedRecordHeader");
            const Key key{in.word(),in.word()};
            const Id n=in.word();
            in.need(n,limit,"recordBeyondPlugin");
            auto [group, added]=plugin.groups.try_emplace(key);
            if (added && ++rows>maxRows) throw Error("tooManyGroups",in.offset-12);
            for (auto* c : {&group->second,&plugin.totals,&out.totals}) {
                ++c->records;
                c->payload+=n;
            }
            in.skip(n);
        }
        if (in.offset!=limit) throw Error("unclaimedPluginData",in.offset);
    }
    if (in.offset!=in.size) throw Error("trailingBytes",in.offset);
    if (20+out.totals.bytes()!=out.size) throw Error("accountingMismatch",in.offset);
    out.sha256=in.digest();
    return out;
}

std::vector<Change> compare(const Inventory& before,const Inventory& after) {
    std::vector<Change> changes;
    both(before.plugins,after.plugins,[&](Id id,const Plugin& a,const Plugin& b){
        Change item{id,a.totals,b.totals,{}};
        both(a.groups,b.groups,[&](Key key,Counts left,Counts right){
            if (left.records!=right.records || left.payload!=right.payload)
                item.groups.push_back({key,left,right});
        });
        if (!item.groups.empty() || a.totals.blocks!=b.totals.blocks)
            changes.push_back(std::move(item));
    });
    return changes;
}
}
