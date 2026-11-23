// Load the updated visibility module first. No real entity or player is modified.
local check = function(ok, message) { if (!ok) throw message; };
local fake = {
    GetAngles = function() { return Vector(0, 90, 0); },
    GetForwardVector = function() { return Vector(0, 1, 0); },
    // Reproduce Portal 2's misleading native GetLeftVector result.
    GetLeftVector = function() { return Vector(1, 0, 0); },
    GetUpVector = function() { return Vector(0, 0, 1); }
};
local basis = ::PBench.Entity.GetEntityLocalBasis(fake);
check((basis.forward - Vector(0, 1, 0)).Length() < 0.001, "wrong forward");
check((basis.left - Vector(-1, 0, 0)).Length() < 0.001, "local Y was reflected");
check(basis.forward.Cross(basis.left).Dot(basis.up) > 0.999,
    "local basis is not a proper rotation");
local world = ::PBench.Entity.EngineLocalPointToWorld(
    Vector(832, -13, 256), basis, Vector(2, 3, 4));
check((world - Vector(829, -11, 260)).Length() < 0.001,
    "asymmetric local point was reflected");
fake.GetAngles = function() { throw "angles unavailable"; };
local fallback = ::PBench.Entity.GetEntityLocalBasis(fake);
check(fallback != null && (fallback.left - Vector(-1, 0, 0)).Length() < 0.001,
    "native-vector fallback has a different Y convention");
printl("PBENCH_ENTITY_LOCAL_BASIS_TEST_PASSED");
