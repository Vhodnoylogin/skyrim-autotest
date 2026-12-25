#pragma once
// Test-only FSMP 4.1.1 instrumentation. Included from the private staged copy.
#include "ContactApi.h"
#include "hdtSkyrimBone.h"
#include <BulletCollision/CollisionDispatch/btCollisionDispatcher.h>

namespace fsmp_probe {
inline Frame data{};
inline btVector3 origin;

inline void begin(const btVector3& center) noexcept
{
    origin=center;
    data.substeps=data.count=data.dropped=0;
}

inline void afterSolve(btDispatcher& dispatcher) noexcept
{
    ++data.substeps;
    const auto count=dispatcher.getNumManifolds();
    for(int i=0;i<count;++i) {
        const auto* pair=dispatcher.getManifoldByIndexInternal(i);
        if(!pair) { ++data.dropped; continue; }
        for(int k=0;k<pair->getNumContacts();++k) {
            if(data.count>=capacity) { ++data.dropped; continue; }
            auto& row=data.points[data.count++];
            const auto& p=pair->getContactPoint(k);
            row.a=reinterpret_cast<Key>(pair->getBody0());
            row.b=reinterpret_cast<Key>(pair->getBody1());
            row.substep=data.substeps;
            row.distance=p.getDistance();
            row.appliedImpulse=p.getAppliedImpulse();
            for(int axis=0;axis<3;++axis) {
                row.pointA[axis]=p.getPositionWorldOnA()[axis]+origin[axis];
                row.pointB[axis]=p.getPositionWorldOnB()[axis]+origin[axis];
                row.normalB[axis]=p.m_normalWorldOnB[axis];
            }
        }
    }
}

inline bool owner(Key key,Owner& out) noexcept
{
    const auto* rigid=reinterpret_cast<const btRigidBody*>(key);
    if(!rigid) return false;
    const auto* base=static_cast<const hdt::SkinnedMeshBone*>(rigid->getUserPointer());
    if (!base || &base->m_rig!=rigid) return false;
    // This source revision constructs SkyrimBone for the Skyrim world.
    const auto* bone=static_cast<const hdt::SkyrimBone*>(base);
    if(!bone->m_node || !bone->m_skeleton) return false;
    out={reinterpret_cast<Key>(bone->m_node.get()),reinterpret_cast<Key>(bone->m_skeleton.get()),
         bone->m_gravityFactor,bone->m_windFactor};
    return true;
}

inline const Frame* solved() noexcept { return &data; }
}
