using System.Collections.Generic;
using Factory.Floor;
using NUnit.Framework;
using UnityEngine;

namespace Factory.Tests.Floor
{
    public sealed class DestroyerTests
    {
        GameObject target;

        [SetUp]
        public void CreateTarget()
        {
            target = new GameObject("DestroyerTarget");
        }

        [TearDown]
        public void RemoveTarget()
        {
            Object.DestroyImmediate(target);
        }

        [Test]
        public void WhilePlayingTheDestructionIsDeferredToTheCaller()
        {
            var deferred = new List<Object>();

            Destroyer.Dispose(target, true, deferred.Add);

            CollectionAssert.AreEqual(new Object[] { target }, deferred);
            Assert.IsFalse(target == null, "the object is only handed over, not destroyed here");
        }

        [Test]
        public void WhileNotPlayingTheObjectIsDestroyedAtOnce()
        {
            var deferred = new List<Object>();

            Destroyer.Dispose(target, false, deferred.Add);

            Assert.IsTrue(target == null);
            Assert.IsEmpty(deferred);
        }

        [TestCase(true)]
        [TestCase(false)]
        public void ANullTargetIsANoOp(bool playing)
        {
            var deferred = new List<Object>();

            Assert.DoesNotThrow(() => Destroyer.Dispose(null, playing, deferred.Add));

            Assert.IsEmpty(deferred);
        }

        [Test]
        public void AnAlreadyDestroyedTargetIsANoOp()
        {
            var deferred = new List<Object>();
            Object.DestroyImmediate(target);

            Destroyer.Dispose(target, true, deferred.Add);

            Assert.IsEmpty(deferred);
        }

        [Test]
        public void TheDefaultOverloadDestroysImmediatelyOutsidePlayMode()
        {
            Assert.IsFalse(Application.isPlaying);

            Destroyer.Dispose(target);

            Assert.IsTrue(target == null);
        }
    }
}
