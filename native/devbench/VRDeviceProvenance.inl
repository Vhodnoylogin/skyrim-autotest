// Included inside DevBench VRInput.cpp's private namespace after its original call helpers.
		constexpr auto kProvenanceContract = "devbench.input.vrProvenance/1";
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

		ReportedDevices ReadReportedDevices(vr::IVRSystem* a_system)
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

		json ObserveTrackedSetProvenance(const json& a_args)
		{
			const auto nonce = a_args.value("nonce", std::string{});
			if (a_args.size() != 3 || a_args.value("device", std::string{}) != kDevice ||
				nonce.size() != 32 || !std::ranges::all_of(nonce, [](char a_character) {
					return (a_character >= '0' && a_character <= '9') || (a_character >= 'a' && a_character <= 'f');
				}))
				throw ToolError(400, "observeProvenance requires only device, action and a 32-character lowercase hex nonce");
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
			const auto devices = ReadReportedDevices(system);

			vr::TrackedDevicePose_t hmd{};
			g_getTrackingPose(system, origin, 0.0f, &hmd, 1);
			VRTrackedInputFrame frame;
			frame.originCode = static_cast<std::int32_t>(origin);
			frame.hmd = VerifiedProvenancePose(hmd, devices[0].index);
			frame.left = ReadProvenanceHand(system, origin, devices[1].index);
			frame.right = ReadProvenanceHand(system, origin, devices[2].index);

			if (ReadProvenanceInterfaces() != interfaces || compositor->GetTrackingSpace() != origin ||
				ReadReportedDevices(system) != devices || ReadProvenanceInterfaces() != interfaces ||
				compositor->GetTrackingSpace() != origin || IdleProvenanceGeneration() != generation)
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
			}
			readings["left"]["controllerReadSucceeded"] = true;
			readings["right"]["controllerReadSucceeded"] = true;
			return json{ { "contract", kProvenanceContract }, { "device", kDevice },
				{ "action", "observeProvenance" }, { "source", "openvr_original_driver_reported" },
				{ "nonce", nonce }, { "producerPid", GetCurrentProcessId() },
				{ "producerBeginNs", duration_cast<nanoseconds>(begin.time_since_epoch()).count() },
				{ "producerEndNs", duration_cast<nanoseconds>(end.time_since_epoch()).count() },
				{ "idleOverrideGeneration", generation }, { "readings", std::move(readings) } };
		}
