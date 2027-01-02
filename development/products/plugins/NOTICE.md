# Optional plugin sources

The CBPC event window and FSMP observation code adapt work from CLAW revision
`9ed12c0d208f3480db5fd5b257233380cca16954`. Relevant paths under
`development/claw` include `test/cpp/vr_cbpc_events`, `test/cpp/fsmp_step_witness`,
`test/cpp/fsmp_pair_contact` and `src/cpp/stock-fsmp/FsmpOwnership.h`.
The FSMP build includes the ownership header, route pins and public plugin
declarations from the CLAW revision pinned in development/products/plugins/sdk/sdk-lock.json.
These are build inputs. The runtime does not require CLAW.

The external headers and binaries retain their respective upstream terms. See
`src/cpp/stock-fsmp/upstream/{FSMP-LICENSE,FSMP-EXCEPTIONS,Bullet-LICENSE}`
in that CLAW checkout, and the licenses in the specific FSMP, CommonLib, SKSE
and DevBench source distributions used for a build. The Physics archive
includes the DevBench 1.44.0 interface and license texts under licenses/devbench/. This directory contains
no upstream DLLs. The diagnostic generator changes a fresh local copy of
FSMP source for private tests. Keep that build and its provenance separate
from the runtime distribution.

Geometry adapts the bounded stream checks, triangle fingerprint and
partition mapping strategy from CLAW `test/cpp/geometry_witness` and the
skinned extent fallback from `src/cpp/src/PhysicsRuntime.cpp` at the revision
above. It uses the two editions' CommonLib accessors. The MorphBench
skincheck experiments informed the pose, time and identity requirements.
No mod-specific meshes, reference IDs or target indices are embedded.

The MIT License (MIT)
Copyright (c) 2026 CLAW contributors
https://opensource.org/license/mit

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
