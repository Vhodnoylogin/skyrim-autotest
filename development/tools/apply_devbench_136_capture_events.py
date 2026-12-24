"""Stage opt-in capture-event custody in a pinned external DevBench checkout.

Default is read-only review. --apply changes one external translation unit.
The renderer provider and game's installed files are separate from this recipe.
"""

import argparse
import json
from pathlib import Path
import subprocess

if __package__:
    from . import apply_devbench_136_arraydecode as safety
    from .apply_devbench_136_hit_witness import stage
else:
    import apply_devbench_136_arraydecode as safety
    from apply_devbench_136_hit_witness import stage


BEFORE = '9c5f1413c6d9d4865127fbf0383f5aafeaef6d672b5bc9f7b1665b4c386c80fa'
CAPTURE = 'src/Capture.cpp'
RECEIPT = 'capture-event-staging.json'


STRICT_WAIT = b'''\t\tReady AwaitProviderEvent(std::uint64_t a_sinceSeq, const std::string& a_requestId,
\t\t\tconst fs::path& a_path, long a_timeoutMs, long a_pollMs)
\t\t{
\t\t\tReady ready;
\t\t\tready.readyBy = "event";
\t\t\tif (!g_events) {
\t\t\t\tready.error = "capture event bus unavailable";
\t\t\t\tready.providerFailure = "event_bus_unavailable";
\t\t\t\treturn ready;
\t\t\t}
\t\t\tconst auto expectedPath = GenericPath(a_path);
\t\t\tconst auto deadline = steady_clock::now() + milliseconds(a_timeoutMs);
\t\t\tbool witnessed = false;
\t\t\twhile (steady_clock::now() < deadline) {
\t\t\t\tfor (const auto& ev : g_events->Since(a_sinceSeq)) {
\t\t\t\t\ta_sinceSeq = ev.seq;
\t\t\t\t\tif (ev.topic != "capture.ready" || !ev.payload.is_object() ||
\t\t\t\t\t\tev.payload.value("requestId", json{}) != a_requestId)
\t\t\t\t\t\tcontinue;
\t\t\t\t\tif (!ev.payload.contains("ok") || !ev.payload["ok"].is_boolean() || !ev.payload["ok"].get<bool>()) {
\t\t\t\t\t\tconst auto reason = ev.payload.value("error", json{});
\t\t\t\t\t\tready.error = reason.is_string() ? reason.get<std::string>() : "provider reported failure";
\t\t\t\t\t\tready.providerFailure = "provider_failed";
\t\t\t\t\t\treturn ready;
\t\t\t\t\t}
\t\t\t\t\tif (ev.payload.contains("path") && ev.payload["path"] != expectedPath) {
\t\t\t\t\t\tready.error = "provider reported a different capture path";
\t\t\t\t\t\tready.providerFailure = "provider_path_mismatch";
\t\t\t\t\t\treturn ready;
\t\t\t\t\t}
\t\t\t\t\tif (witnessed ||
\t\t\t\t\t\t(ev.payload.contains("uiExcluded") && !ev.payload["uiExcluded"].is_boolean()) ||
\t\t\t\t\t\t(ev.payload.contains("width") && !ValidCaptureDimension(ev.payload["width"])) ||
\t\t\t\t\t\t(ev.payload.contains("height") && !ValidCaptureDimension(ev.payload["height"]))) {
\t\t\t\t\t\tready.error = "duplicate or malformed provider capture event";
\t\t\t\t\t\tready.providerFailure = "invalid_provider_event";
\t\t\t\t\t\treturn ready;
\t\t\t\t\t}
\t\t\t\t\twitnessed = true;
\t\t\t\t\tif (ev.payload.contains("uiExcluded"))
\t\t\t\t\t\tready.uiExcluded = ev.payload["uiExcluded"].get<bool>();
\t\t\t\t\tif (ev.payload.contains("width"))
\t\t\t\t\t\tready.width = ev.payload["width"].get<int>();
\t\t\t\t\tif (ev.payload.contains("height"))
\t\t\t\t\t\tready.height = ev.payload["height"].get<int>();
\t\t\t\t}
\t\t\t\tif (witnessed) {
\t\t\t\t\t// Hold the same no-sharing handle when checking the completed file size.
\t\t\t\t\tconst std::unique_ptr<void, HandleCloser> file(CreateFileW(a_path.c_str(), GENERIC_READ, 0,
\t\t\t\t\t\tnullptr, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
\t\t\t\t\tFILE_ATTRIBUTE_TAG_INFO attributes{};
\t\t\t\t\tLARGE_INTEGER size{};
\t\t\t\t\tif (file && file.get() != INVALID_HANDLE_VALUE && GetFileType(file.get()) == FILE_TYPE_DISK &&
\t\t\t\t\t\tGetFileInformationByHandleEx(file.get(), FileAttributeTagInfo, &attributes, sizeof(attributes)) &&
\t\t\t\t\t\t!(attributes.FileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) &&
\t\t\t\t\t\tGetFileSizeEx(file.get(), &size) && size.QuadPart > 0) {
\t\t\t\t\t\tready.ok = true;
\t\t\t\t\t\tready.bytes = static_cast<std::uintmax_t>(size.QuadPart);
\t\t\t\t\t\treturn ready;
\t\t\t\t\t}
\t\t\t\t}
\t\t\t\tstd::this_thread::sleep_until(std::min(deadline,
\t\t\t\t\tsteady_clock::now() + milliseconds(std::max(1L, a_pollMs))));
\t\t\t}
\t\t\tready.error = witnessed ? "capture event arrived but its output did not close with nonzero bytes" :
\t\t\t\t"timed out waiting for the matching capture provider event";
\t\t\treturn ready;
\t\t}

'''


READY_SIGNATURE = (b'\t\tReady AwaitArtifact(std::uint64_t a_sinceSeq, const std::string& a_requestId,\n'
                   b'\t\t\tconst fs::path& a_path, long a_timeoutMs, long a_pollMs)\n\t\t{\n')
STRICT_ARGUMENT = b'''\t\tif (const auto strict = a_args.find("requireProviderEvent"); strict != a_args.end()) {
\t\t\tif (!strict->is_boolean())
\t\t\t\tthrow ToolError(400, "requireProviderEvent must be boolean");
\t\t\tconst auto action = a_args.value("action", std::string("capture"));
\t\t\tif (strict->get<bool>() && (kind == "auto" || kind == "native" || kind == "providers" ||
\t\t\t\tkind == "extensions" || (action != "capture" && action != "screenshot") || a_args.value("allowNative", false)))
\t\t\t\tthrow ToolError(400, "requireProviderEvent needs an explicitly named single-shot provider with no native fallback");
\t\t}
'''
DIMENSION = b'''\t\tbool ValidCaptureDimension(const json& a_value)
\t\t{
\t\t\tif (!a_value.is_number_integer())
\t\t\t\treturn false;
\t\t\tif (a_value.is_number_unsigned()) {
\t\t\t\tconst auto value = a_value.get<std::uint64_t>();
\t\t\t\treturn value > 0 && value <= static_cast<std::uint64_t>((std::numeric_limits<int>::max)());
\t\t\t}
\t\t\tconst auto value = a_value.get<std::int64_t>();
\t\t\treturn value > 0 && value <= (std::numeric_limits<int>::max)();
\t\t}

'''
DESCRIPTOR = b'\t\t\t\t\t\t\t\t{ "resolveRealPath", json{'


def transform(original):
    text = safety.canonical(original)
    if safety.digest(text) != BEFORE:
        raise ValueError('DevBench Capture.cpp differs from the exact pinned preimage')
    edits = (
        (b'#include <map>\n', b'#include <limits>\n#include <map>\n'),
        (b'\t\t\tstd::string         error;\n', b'\t\t\tstd::string         error;\n\t\t\tstd::string         providerFailure;\n'),
        (READY_SIGNATURE, DIMENSION + STRICT_WAIT + READY_SIGNATURE.replace(
            b'long a_pollMs)', b'long a_pollMs, bool a_requireProviderEvent)') +
         b'\t\t\tif (a_requireProviderEvent)\n\t\t\t\treturn AwaitProviderEvent(a_sinceSeq, a_requestId, a_path, a_timeoutMs, a_pollMs);\n'),
        (b'\t\t\tconst Ready ready = AwaitArtifact(sinceSeq, requestId, outputPath, timeoutMs, pollMs);\n',
         b'\t\t\tconst bool requireProviderEvent = a_args.value("requireProviderEvent", false);\n'
         b'\t\t\tconst Ready ready = AwaitArtifact(sinceSeq, requestId, outputPath, timeoutMs, pollMs, requireProviderEvent);\n'),
        (b'\t\t\t\tPublishAbandoned(requestId, GenericPath(outputPath), providerArgs, "timeout");\n'
         b'\t\t\t\tthrow ToolError(504, std::format("capture provider \'{}\' did not deliver: {}", a_providerKey, ready.error));\n',
         b'\t\t\t\tconst bool providerFailed = requireProviderEvent && !ready.providerFailure.empty();\n'
         b'\t\t\t\tPublishAbandoned(requestId, GenericPath(outputPath), providerArgs, providerFailed ? ready.providerFailure : "timeout");\n'
         b'\t\t\t\tthrow ToolError(providerFailed ? 502 : 504, std::format("capture provider \'{}\' did not deliver: {}", a_providerKey, ready.error));\n'),
        (b'\t\tif (kind == "providers") {\n', STRICT_ARGUMENT + b'\t\tif (kind == "providers") {\n'),
        (DESCRIPTOR,
         b'\t\t\t\t\t\t\t\t{ "requireProviderEvent", json{ { "type", "boolean" }, { "description", "named single-shot provider only: require a matching capture.ready event and a closed output file (default false)" } } },\n'
         + DESCRIPTOR),
    )
    for before, after in edits:
        if text.count(before) != 1:
            raise ValueError('DevBench capture event staging seam is unavailable or ambiguous')
        text = text.replace(before, after, 1)
    return safety.original_eol(text, original)


def prepare(path, version='1.36.0'):
    commit, _ = safety.RELEASES[version]
    source = safety.external_source(path)

    def git(directory, *args):
        return subprocess.check_output(['git', '-C', str(directory), *args],
                                       stderr=subprocess.PIPE, timeout=30)

    if Path(git(source, 'rev-parse', '--show-toplevel').decode().strip()).resolve() != source:
        raise ValueError('Provide the independent disposable DevBench checkout root')
    if git(source, 'remote', 'get-url', 'origin').decode().strip() != 'https://github.com/alandtse/devbench.git':
        raise ValueError('Unexpected official DevBench remote')
    for relative, expected in {'.': commit, **safety.SUBMODULES}.items():
        if git(source / relative, 'rev-parse', 'HEAD').decode().strip() != expected:
            raise ValueError('Exact pinned source commit required: ' + relative)
    target = source / CAPTURE
    receipt = source.parent / RECEIPT
    if target.is_symlink() or not target.resolve().is_relative_to(source) or receipt.is_symlink() or receipt.exists():
        raise ValueError('Unsafe capture staging path or staging receipt already exists')
    original = target.read_bytes()
    output = transform(original)
    if safety.canonical(original) != git(source, 'show', f'{commit}:{CAPTURE}'):
        raise ValueError('Capture.cpp differs from its pinned Git blob')
    result = {'schemaVersion': 1, 'source': str(source), 'devBenchCommit': commit, 'devBenchVersion': version,
              'submodules': safety.SUBMODULES, 'wireCapability': 'requireProviderEvent',
              'gameValidated': False, 'installedFilesChanged': False, 'buildPerformed': False,
              'beforeSha256': {CAPTURE: safety.digest(original)}, 'stagedSha256': {CAPTURE: safety.digest(output)}}
    return source, {target: original}, {target: output}, receipt, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--devbench-version', choices=safety.RELEASES, default='1.36.0')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    plan = prepare(args.source, args.devbench_version)
    if args.apply:
        result = stage(plan)
    else:
        result = {**plan[-1], 'reviewOnly': True, 'writesPerformed': False, 'receipt': str(plan[-2])}
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
