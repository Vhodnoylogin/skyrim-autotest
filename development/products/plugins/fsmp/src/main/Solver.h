#pragma once
// Reuses CLAW stock-fsmp/FsmpOwnership.h and the fsmp_step_witness ABI checks.
// All Bullet getters are callback-local. Only copied values and equality tokens survive.
#include "ContactApi.h"
#include <FsmpOwnership.h>
#include <BulletDynamics/ConstraintSolver/btGeneric6DofSpring2Constraint.h>
#include <BulletCollision/CollisionShapes/btCapsuleShape.h>
#include <BulletCollision/CollisionShapes/btSphereShape.h>
#include <BulletCollision/CollisionShapes/btBoxShape.h>

namespace observer {
using fsmp_probe::Key;
using Vec=std::array<float,3>;
using Axes=std::array<float,6>;

static_assert(BT_BULLET_VERSION==325 && sizeof(btScalar)==4 && sizeof(btTransform)==64);
static_assert(sizeof(btRigidBody)==784 && sizeof(btCollisionObject)==384);
static_assert(sizeof(btAlignedObjectArray<btCollisionObject*>)==32 && sizeof(btTypedConstraint)==80);
static_assert(sizeof(btGeneric6DofSpring2Constraint)==1664 && D6_SPRING_2_CONSTRAINT_TYPE==12);
static_assert(sizeof(btTranslationalLimitMotor2)==352 && sizeof(btRotationalLimitMotor2)==96);

inline Vec vec(const btVector3& v) {return {v[0],v[1],v[2]};}
inline Key key(const void* ptr) { return reinterpret_cast<Key>(ptr); }

struct Pose {
    Vec position,linear,angular;
    std::array<Vec,3> basis;
};
struct Body {
    Key id;
    fsmp_probe::Owner owner;
    Pose pose;
    int flags,type,group,mask,upAxis;
    float invMass,linearDamping,angularDamping,friction,restitution,radius,halfHeight;
    Vec invInertia,scale,halfExtents;
};
struct Link {
    Key id,a,b;
    int type;
    bool enabled;
    Axes lower,upper,stiffness,damping,stopErp;
    std::array<bool,6> spring;
};
struct Capture {
    std::uint64_t ns;
    std::uint32_t frame;
    float dt;
    unsigned count,unresolved;
    bool truncated;
    std::array<Body,512> bodies;
};
struct Step {
    std::uint64_t sequence;
    Capture before,after;
    unsigned linkCount;
    std::array<Link,256> links;
    fsmp_probe::Frame contacts;
};

inline void readLink(btTypedConstraint& edge, Link& row)
{
    row={};
    row.id=key(&edge);
    row.a=key(&edge.getRigidBodyA());
    row.b=key(&edge.getRigidBodyB());
    row.enabled=edge.isEnabled();
    row.type=edge.getConstraintType();
    if(row.type!=D6_SPRING_2_CONSTRAINT_TYPE) return;
    auto& joint=static_cast<btGeneric6DofSpring2Constraint&>(edge);
    const auto* linear=joint.getTranslationalLimitMotor();
    for (int i=0;i<3;++i) {
        row.lower[i]=linear->m_lowerLimit[i];
        row.upper[i]=linear->m_upperLimit[i];
        row.spring[i]=linear->m_enableSpring[i];
        row.stiffness[i]=linear->m_springStiffness[i];
        row.damping[i]=linear->m_springDamping[i];
        row.stopErp[i]=linear->m_stopERP[i];
        const auto* a=joint.getRotationalLimitMotor(i);
        row.lower[i+3]=a->m_loLimit;
        row.upper[i+3]=a->m_hiLimit;
        row.spring[i+3]=a->m_enableSpring;
        row.stiffness[i+3]=a->m_springStiffness;
        row.damping[i+3]=a->m_springDamping;
        row.stopErp[i+3]=a->m_stopERP;
    }
}

inline void readBody(const btRigidBody& body, Body& row)
{
    const auto& t=body.getWorldTransform();
    row.id=key(&body);
    row.pose.position=vec(t.getOrigin());
    for (int i=0;i<3;++i) row.pose.basis[i]=vec(t.getBasis()[i]);
    row.pose.linear=vec(body.getLinearVelocity());
    row.pose.angular=vec(body.getAngularVelocity());
    row.flags=body.getCollisionFlags();
    row.invMass=body.getInvMass();
    row.invInertia=vec(body.getInvInertiaDiagLocal());
    row.linearDamping=body.getLinearDamping();
    row.angularDamping=body.getAngularDamping();
    row.friction=body.getFriction();
    row.restitution=body.getRestitution();
    row.group=row.mask=-1;
    if (const auto* proxy=body.getBroadphaseHandle()) {
        row.group=proxy->m_collisionFilterGroup;
        row.mask=proxy->m_collisionFilterMask;
    }
    const auto* shape=body.getCollisionShape();
    row.type=shape ? shape->getShapeType() : -1;
    if(!shape) return;
    row.scale=vec(shape->getLocalScaling());
    switch(row.type) {
    case SPHERE_SHAPE_PROXYTYPE:
        row.radius=static_cast<const btSphereShape*>(shape)->getRadius();
        break;
    case CAPSULE_SHAPE_PROXYTYPE: {
        const auto& cap=*static_cast<const btCapsuleShape*>(shape);
        row.radius=cap.getRadius();
        row.halfHeight=cap.getHalfHeight();
        row.upAxis=cap.getUpAxis();
        break;
    }
    case BOX_SHAPE_PROXYTYPE:
        row.halfExtents=vec(static_cast<const btBoxShape*>(shape)->getHalfExtentsWithMargin());
        break;
    }
}

// A PreStep and PostStep pair bounds one FSMP host interval. This is not a count
// of Bullet substeps. The optional diagnostic ABI reports those separately.
struct Solver {
    claw::fsmp::ProviderLayout layout{};
    const fsmp_probe::Interface* diagnostic{};

    bool resolve(const btRigidBody& body, fsmp_probe::Owner& owner) const
    {
        if (diagnostic) return diagnostic->owner(key(&body),owner);
        const auto pair=claw::fsmp::readBoneOwner(body,layout);
        if (!pair) return false;
        owner={pair->node,pair->skeleton,0,0};
        return true;
    }

    void copy(Capture& out, const btAlignedObjectArray<btCollisionObject*>& objects, Step* after) const
    {
        out.count=out.unresolved=0;
        out.truncated=false;
        if (after) after->contacts.count=after->contacts.dropped=after->contacts.substeps=0;
        if (objects.size()<0 || objects.size()>16384) { out.truncated=true; return; }
        for(int i=0;i<objects.size();++i) {
            auto* object=objects[i];
            auto* body=object?btRigidBody::upcast(object):nullptr;
            if (!body) continue;
            if (out.count==out.bodies.size()) { out.truncated=true; break; }
            auto& row=out.bodies[out.count];
            row={};
            if (!resolve(*body,row.owner)) { ++out.unresolved; continue; }
            readBody(*body,row);
            ++out.count;
            if (!after) continue;
            const int count=body->getNumConstraintRefs();
            if (count<0 || count>128) { out.truncated=true; continue; }
            for(int j=0;j<count;++j) {
                auto* edge=body->getConstraintRef(j);
                if(!edge) { out.truncated=true; continue; }
                if (after->linkCount==after->links.size()) { out.truncated=true; break; }
                // Bullet stores the same constraint on both bodies.
                if (&edge->getRigidBodyA()==body) readLink(*edge,after->links[after->linkCount++]);
            }
        }
        if (after && diagnostic) {
            const auto* src=diagnostic->solved();
            if(!src || src->count>fsmp_probe::capacity) {out.truncated=true;return;}
            auto& dst=after->contacts;
            dst.count=src->count;
            dst.dropped=src->dropped;
            dst.substeps=src->substeps;
            std::copy_n(src->points,src->count,dst.points);
        }
    }
};
}
