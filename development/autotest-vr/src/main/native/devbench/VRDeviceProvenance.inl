// Included inside DevBench VRInput.cpp's private namespace after its original call helpers.
		constexpr auto kProvenanceContract = "devbench.input.vrProvenance/1";
		constexpr auto kDriverProvenanceContract = "devbench.input.vrDriverProvenance/1";
		constexpr auto kDriverProvenanceAction = "observeDriverProvenance";
		constexpr auto kProvenanceMaximum = milliseconds(250);

		using DeviceKey = std::array<unsigned char, 32>;

		DeviceKey PrivateDeviceKey(vr::IVRSystem* a_system, vr::TrackedDeviceIndex_t a_index,
			vr::ETrackedDeviceProperty a_property)
		{
			static const auto salt = [] {
				DeviceKey bytes{};
				if (BCryptGenRandom(nullptr, bytes.data(), static_cast<ULONG>(bytes.size()),
						BCRYPT_USE_SYSTEM_PREFERRED_RNG) < 0)
					throw ToolError(503, "VR provenance identity salt is unavailable");
				return bytes;
			}();

			std::array<unsigned char, 256 + DeviceKey{}.size()> data{};
			std::ranges::copy(salt, data.begin());
			auto* value = reinterpret_cast<char*>(data.data() + salt.size());
			vr::ETrackedPropertyError error{};
			const auto length = a_system->GetStringTrackedDeviceProperty(
				a_index, a_property, value, static_cast<std::uint32_t>(data.size() - salt.size()), &error);
			if (error != vr::TrackedProp_Success || length < 2 || length > data.size() - salt.size() ||
				std::memchr(value, '\0', length) != value + length - 1) {
				SecureZeroMemory(data.data(), data.size());
				throw ToolError(503, "VR provenance device identity is unavailable or malformed");
			}

			DeviceKey result{};
			const auto status = BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0, data.data(),
				static_cast<ULONG>(salt.size() + length - 1), result.data(), static_cast<ULONG>(result.size()));
			SecureZeroMemory(data.data(), data.size());
			if (status < 0)
				throw ToolError(503, "VR provenance device identity digest failed");
			return result;
		}

		std::string DeviceKeyHex(const DeviceKey& a_key)
		{
			std::string text;
			text.reserve(a_key.size() * 2);
			for (const auto byte : a_key) {
				constexpr std::string_view digits = "0123456789abcdef";
				text += digits[byte >> 4];
				text += digits[byte & 15];
			}
			return text;
		}

		struct DriverReportedDevice
		{
			vr::TrackedDeviceIndex_t index{};
			DeviceKey serialKey;
			DeviceKey trackingSystemKey;
			bool operator==(const DriverReportedDevice&) const = default;
		};

		using ReportedDevices = std::array<DriverReportedDevice, 3>;

		ReportedDevices ReadReportedDevices(vr::IVRSystem* a_system, vr::DriverHandle_t a_parentDriver)
		{
			const std::array indices{ vr::k_unTrackedDeviceIndex_Hmd,
				g_roleIndex(a_system, vr::TrackedControllerRole_LeftHand),
				g_roleIndex(a_system, vr::TrackedControllerRole_RightHand) };
			if (indices[1] == indices[0] || indices[2] == indices[0] || indices[1] == indices[2] ||
				indices[1] >= vr::k_unMaxTrackedDeviceCount || indices[2] >= vr::k_unMaxTrackedDeviceCount)
				throw ToolError(503, "VR provenance needs three distinct tracked devices");

			if (g_deviceClass(a_system, indices[0]) != vr::TrackedDeviceClass_HMD ||
				g_deviceClass(a_system, indices[1]) != vr::TrackedDeviceClass_Controller ||
				g_deviceClass(a_system, indices[2]) != vr::TrackedDeviceClass_Controller ||
				g_indexRole(a_system, indices[1]) != vr::TrackedControllerRole_LeftHand ||
				g_indexRole(a_system, indices[2]) != vr::TrackedControllerRole_RightHand)
				throw ToolError(503, "VR provenance device roles or classes disagree");

			ReportedDevices devices{};
			for (std::size_t i = 0; i < indices.size(); ++i) {
				const auto index = indices[i];
				if (!g_connected(a_system, index))
					throw ToolError(503, "VR provenance tracked device is disconnected");
				if (a_parentDriver != vr::k_ulInvalidDriverHandle) {
					vr::ETrackedPropertyError error = vr::TrackedProp_UnknownProperty;
					const auto parent = g_uint64Property(a_system, index, vr::Prop_ParentDriver_Uint64, &error);
					if (error != vr::TrackedProp_Success || parent == vr::k_ulInvalidDriverHandle)
						throw ToolError(503, "VR provenance parent driver is unavailable");
					if (parent != a_parentDriver)
						throw ToolError(409, "VR provenance device does not belong to the requested driver");
				}
				devices[i] = { index, PrivateDeviceKey(a_system, index, vr::Prop_SerialNumber_String),
					PrivateDeviceKey(a_system, index, vr::Prop_TrackingSystemName_String) };
			}
			if (devices[0].serialKey == devices[1].serialKey || devices[0].serialKey == devices[2].serialKey ||
				devices[1].serialKey == devices[2].serialKey)
				throw ToolError(503, "VR provenance device identities are ambiguous");
			return devices;
		}

		VRTrackedPoseState VerifiedProvenancePose(const vr::TrackedDevicePose_t& a_pose,
			vr::TrackedDeviceIndex_t a_index)
		{
			const auto pose = ReadPose(a_pose, a_index);
			const auto finite = [](float a_value) { return std::isfinite(a_value); };
			if (!pose.connected || !pose.valid || a_pose.eTrackingResult != vr::TrackingResult_Running_OK ||
				!std::ranges::all_of(pose.matrix, finite) ||
				!std::ranges::all_of(pose.velocity, finite) ||
				!std::ranges::all_of(pose.angularVelocity, finite))
				throw ToolError(503, "VR provenance pose is invalid");
			return pose;
		}

		VRTrackedDeviceState ReadProvenanceHand(vr::IVRSystem* a_system, vr::ETrackingUniverseOrigin a_origin,
			vr::TrackedDeviceIndex_t a_index)
		{
			vr::VRControllerState_t state{};
			vr::TrackedDevicePose_t pose{};
			if (!g_controllerStatePose(a_system, a_origin, a_index, &state, sizeof(state), &pose))
				throw ToolError(503, "VR provenance controller state and pose read failed");

			VRTrackedDeviceState result;
			result.pose = VerifiedProvenancePose(pose, a_index);
			result.controller.packetNumber = state.unPacketNum;
			result.controller.pressed = state.ulButtonPressed;
			result.controller.touched = state.ulButtonTouched;
			for (std::size_t i = 0; i < std::size(state.rAxis); ++i) {
				const auto axis = state.rAxis[i];
				if (!std::isfinite(axis.x) || !std::isfinite(axis.y))
					throw ToolError(503, "VR provenance controller axes are invalid");
				result.controller.axes[i * 2] = axis.x;
				result.controller.axes[i * 2 + 1] = axis.y;
			}
			return result;
		}

		struct ProvenanceInterfaces
		{
			vr::IVRSystem* system;
			vr::IVRCompositor* compositor;
			bool operator==(const ProvenanceInterfaces&) const = default;
		};

		ProvenanceInterfaces ReadProvenanceInterfaces()
		{
			const auto* openvr = RE::BSOpenVR::GetSingleton();
			if (!openvr)
				return { nullptr, nullptr };
			auto* compositor = RE::BSOpenVR::GetIVRCompositor();
			return { openvr->vrSystem, compositor ? compositor : openvr->vrContext.vrCompositor };
		}

		std::uint64_t IdleProvenanceGeneration()
		{
			const auto status = VRTrackedSetManager::Get().Status();
			if (status.at("active").get<bool>() || status.at("starting").get<bool>() ||
				status.at("restoring").get<bool>() || status.at("restorationAttemptActive").get<bool>())
				throw ToolError(409, "VR provenance requires an idle DevBench input override");
			return status.at("generation").get<std::uint64_t>();
		}

		// Use the game's already mapped sibling API. Resolving a typed export in that
		// exact module neither starts another OpenVR client nor shuts down Skyrim's.
		class GameOpenVRModule
		{
		public:
			GameOpenVRModule()
			{
				std::array<wchar_t, 32768> image{};
				const auto length = GetModuleFileNameW(nullptr, image.data(), static_cast<DWORD>(image.size()));
				if (length == 0 || length >= image.size())
					throw ToolError(503, "VR provenance game executable path is unavailable");
				std::wstring path(image.data(), length);
				const auto slash = path.find_last_of(L"\\/");
				if (slash == std::wstring::npos)
					throw ToolError(503, "VR provenance game executable directory is unavailable");
				path.replace(slash + 1, std::wstring::npos, L"openvr_api.dll");
				if (!GetModuleHandleExW(0, path.c_str(), &module))
					throw ToolError(503, "VR provenance requires the game's mapped OpenVR API");
			}

			GameOpenVRModule(const GameOpenVRModule&) = delete;
			GameOpenVRModule& operator=(const GameOpenVRModule&) = delete;

			~GameOpenVRModule() { FreeLibrary(module); }

			vr::IVRDriverManager* DriverManager() const
			{
				const auto address = GetProcAddress(module, "VR_GetGenericInterface");
				if (!address)
					throw ToolError(503, "VR provenance game OpenVR interface export is unavailable");
				const auto getInterface = std::bit_cast<decltype(&vr::VR_GetGenericInterface)>(address);
				vr::EVRInitError error = vr::VRInitError_Unknown;
				auto* manager = getInterface(vr::IVRDriverManager_Version, &error);
				if (error != vr::VRInitError_None || !manager)
					throw ToolError(503, "VR provenance game OpenVR driver manager is unavailable");
				return static_cast<vr::IVRDriverManager*>(manager);
			}

		private:
			HMODULE module = nullptr;
		};

		struct RegisteredProvenanceDriver
		{
			vr::IVRDriverManager* manager = nullptr;
			vr::DriverHandle_t handle = vr::k_ulInvalidDriverHandle;
			bool operator==(const RegisteredProvenanceDriver&) const = default;
		};

		RegisteredProvenanceDriver ReadRegisteredDriver(vr::IVRDriverManager* a_manager, const std::string& a_name)
		{
			if (!a_manager)
				throw ToolError(503, "VR provenance game OpenVR driver manager is unavailable");
			const auto count = a_manager->GetDriverCount();
			if (count == 0 || count > 64)
				throw ToolError(503, "VR provenance registered driver inventory is unavailable");

			unsigned matches = 0;
			for (vr::DriverId_t i = 0; i < count; ++i) {
				std::array<char, 256> name{};
				const auto length = a_manager->GetDriverName(i, name.data(), static_cast<std::uint32_t>(name.size()));
				if (length < 2 || length > name.size() || std::memchr(name.data(), '\0', length) != name.data() + length - 1)
					throw ToolError(503, "VR provenance registered driver name is unavailable or malformed");
				if (std::string_view(name.data(), length - 1) == a_name)
					++matches;
			}
			if (matches != 1)
				throw ToolError(503, "VR provenance requires one exact registered driver name");
			const auto handle = a_manager->GetDriverHandle(a_name.c_str());
			if (handle == vr::k_ulInvalidDriverHandle)
				throw ToolError(503, "VR provenance registered driver handle is unavailable");
			return { a_manager, handle };
		}

		using ProvenanceDriverManagerReader = vr::IVRDriverManager* (*)();

		json ObserveTrackedSetProvenance(const json& a_args, ProvenanceDriverManagerReader a_modeledManager = nullptr)
		{
			const auto action = a_args.value("action", std::string{});
			const bool bindDriver = action == kDriverProvenanceAction;
			const auto driverName = bindDriver ? a_args.value("driver", std::string{}) : std::string{};
			const auto nonce = a_args.value("nonce", std::string{});
			if ((action != "observeProvenance" && !bindDriver) || a_args.size() != (bindDriver ? 4u : 3u) ||
				a_args.value("device", std::string{}) != kDevice ||
				nonce.size() != 32 || !std::ranges::all_of(nonce, [](char a_character) {
					return (a_character >= '0' && a_character <= '9') || (a_character >= 'a' && a_character <= 'f');
				}))
				throw ToolError(400, bindDriver ?
					"observeDriverProvenance requires only device, action, driver and a 32-character lowercase hex nonce" :
					"observeProvenance requires only device, action and a 32-character lowercase hex nonce");
			const auto lowercase = [](char a_character) { return a_character >= 'a' && a_character <= 'z'; };
			if (bindDriver && (driverName.empty() || driverName.size() > 32 || !lowercase(driverName.front()) ||
				driverName == "null" || !std::ranges::all_of(driverName, [&](char a_character) {
					return lowercase(a_character) || (a_character >= '0' && a_character <= '9') || a_character == '_';
				})))
				throw ToolError(400, "VR provenance requires a bounded non-null driver name");
			if (!REL::Module::IsVR() || !g_vrReady.load(std::memory_order_acquire))
				throw ToolError(503, "VR provenance hooks are unavailable");

			static std::mutex acquisitionMutex;
			const std::unique_lock lock(acquisitionMutex, std::try_to_lock);
			if (!lock.owns_lock())
				throw ToolError(409, "VR provenance acquisition is busy");

			// This clock brackets reads. It does not timestamp a shared three-device hardware frame.
			const auto begin = steady_clock::now();
			const auto generation = IdleProvenanceGeneration();
			const auto interfaces = ReadProvenanceInterfaces();
			const auto [system, compositor] = interfaces;
			if (!system || !compositor)
				throw ToolError(503, "VR provenance requires the game's OpenVR system and compositor");
			const auto origin = compositor->GetTrackingSpace();
			if (origin < vr::TrackingUniverseSeated || origin > vr::TrackingUniverseRawAndUncalibrated)
				throw ToolError(503, "VR provenance tracking origin is unsupported");
			std::optional<GameOpenVRModule> gameApi;
			if (bindDriver && !a_modeledManager)
				gameApi.emplace();
			const auto readDriver = [&] {
				return ReadRegisteredDriver(a_modeledManager ? a_modeledManager() : gameApi->DriverManager(), driverName);
			};
			const auto driver = bindDriver ? readDriver() : RegisteredProvenanceDriver{};
			const auto devices = ReadReportedDevices(system, driver.handle);

			vr::TrackedDevicePose_t hmd{};
			g_getTrackingPose(system, origin, 0.0f, &hmd, 1);
			VRTrackedInputFrame frame;
			frame.originCode = static_cast<std::int32_t>(origin);
			frame.hmd = VerifiedProvenancePose(hmd, devices[0].index);
			frame.left = ReadProvenanceHand(system, origin, devices[1].index);
			frame.right = ReadProvenanceHand(system, origin, devices[2].index);

			if (ReadProvenanceInterfaces() != interfaces || compositor->GetTrackingSpace() != origin ||
				ReadReportedDevices(system, driver.handle) != devices || (bindDriver && readDriver() != driver) ||
				ReadProvenanceInterfaces() != interfaces || compositor->GetTrackingSpace() != origin ||
				IdleProvenanceGeneration() != generation)
				throw ToolError(409, "VR provenance scope changed during acquisition");

			const auto end = steady_clock::now();
			if (end <= begin || end - begin > kProvenanceMaximum)
				throw ToolError(503, "VR provenance acquisition exceeded its clock bounds");

			static std::uint64_t nextSequence = 1;
			frame.seq = nextSequence++;
			auto readings = VRTrackedInputFrameJson(frame);
			readings.erase("tMs");
			const std::array roles{ "hmd", "left", "right" };
			for (std::size_t i = 0; i < roles.size(); ++i) {
				auto& reading = readings[roles[i]];
				reading["driverReported"] = {
					{ "serialKey", DeviceKeyHex(devices[i].serialKey) },
					{ "trackingSystemKey", DeviceKeyHex(devices[i].trackingSystemKey) },
				};
				if (bindDriver)
					reading["driverReported"]["parentDriver"] = driverName;
			}
			readings["left"]["controllerReadSucceeded"] = true;
			readings["right"]["controllerReadSucceeded"] = true;
			json result{ { "contract", bindDriver ? kDriverProvenanceContract : kProvenanceContract }, { "device", kDevice },
				{ "action", action }, { "source", "openvr_original_driver_reported" },
				{ "nonce", nonce }, { "producerPid", GetCurrentProcessId() },
				{ "producerBeginNs", duration_cast<nanoseconds>(begin.time_since_epoch()).count() },
				{ "producerEndNs", duration_cast<nanoseconds>(end.time_since_epoch()).count() },
				{ "idleOverrideGeneration", generation }, { "readings", std::move(readings) } };
			if (bindDriver)
				result["driver"] = driverName;
			return result;
		}
