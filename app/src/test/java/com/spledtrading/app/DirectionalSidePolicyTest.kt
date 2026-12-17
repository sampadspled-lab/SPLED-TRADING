package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class DirectionalSidePolicyTest {
    @Test fun oppositeSideIsCheckedWhenVoteLeaderFailsWrongWayGuard() {
        assertEquals("SHORT", DirectionalSidePolicy.selectSide(
            5, 5, false, true, 29.0, 12.0, 27.0, 0.36
        ))
    }

    @Test fun strongDmiAndSellerFlowBlockLongEvenWhenLongHasMoreVotes() {
        assertEquals("SHORT", DirectionalSidePolicy.selectSide(
            6, 5, true, true, 31.0, 14.0, 29.0, 0.38
        ))
    }

    @Test fun strongDmiAndBuyerFlowBlockShort() {
        assertEquals("LONG", DirectionalSidePolicy.selectSide(
            5, 6, true, true, 30.0, 28.0, 13.0, 0.64
        ))
    }

    @Test fun doesNotBlindlyFlipWhenOppositeSideDoesNotQualify() {
        assertNull(DirectionalSidePolicy.selectSide(
            5, 3, false, true, 30.0, 11.0, 27.0, 0.35
        ))
    }

    @Test fun ambiguousEqualVotesWithNeutralContextAreRejected() {
        assertNull(DirectionalSidePolicy.selectSide(
            4, 4, true, true, 12.0, 20.0, 19.0, 0.50
        ))
    }

    @Test fun bothIndependentlyQualifiedSidesAreReturnedForFullPlanEvaluation() {
        assertEquals(
            listOf("LONG", "SHORT"),
            DirectionalSidePolicy.eligibleSides(5, 5, true, true, 12.0, 20.0, 19.0, 0.50)
        )
    }

    @Test fun strongOpposingDmiAndFlowRemoveOnlyTheOpposedSideFromEligibility() {
        assertEquals(
            listOf("SHORT"),
            DirectionalSidePolicy.eligibleSides(6, 5, true, true, 31.0, 14.0, 29.0, 0.38)
        )
    }

    @Test fun malformedConfluenceCannotCreateOrFlipDirection() {
        assertEquals("SHORT", DirectionalSidePolicy.selectSide(
            5, 5, false, true, Double.NaN, Double.NaN, Double.NaN, Double.NaN
        ))
    }
}
