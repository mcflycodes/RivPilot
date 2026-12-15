#include "car.h"

namespace {
#define DIM 9
#define EDIM 9
#define MEDIM 9
typedef void (*Hfun)(double *, double *, double *);

double rotational_inertia;

void set_rotational_inertia(double x){ rotational_inertia = x;}

double center_to_front;

void set_center_to_front(double x){ center_to_front = x;}

double center_to_rear;

void set_center_to_rear(double x){ center_to_rear = x;}

double stiffness_front;

void set_stiffness_front(double x){ stiffness_front = x;}

double stiffness_rear;

void set_stiffness_rear(double x){ stiffness_rear = x;}
const static double MAHA_THRESH_25 = 3.8414588206941227;
const static double MAHA_THRESH_24 = 5.991464547107981;
const static double MAHA_THRESH_30 = 3.8414588206941227;
const static double MAHA_THRESH_26 = 3.8414588206941227;
const static double MAHA_THRESH_27 = 3.8414588206941227;
const static double MAHA_THRESH_29 = 3.8414588206941227;
const static double MAHA_THRESH_28 = 3.8414588206941227;
const static double MAHA_THRESH_31 = 3.8414588206941227;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_197531115231636491) {
   out_197531115231636491[0] = delta_x[0] + nom_x[0];
   out_197531115231636491[1] = delta_x[1] + nom_x[1];
   out_197531115231636491[2] = delta_x[2] + nom_x[2];
   out_197531115231636491[3] = delta_x[3] + nom_x[3];
   out_197531115231636491[4] = delta_x[4] + nom_x[4];
   out_197531115231636491[5] = delta_x[5] + nom_x[5];
   out_197531115231636491[6] = delta_x[6] + nom_x[6];
   out_197531115231636491[7] = delta_x[7] + nom_x[7];
   out_197531115231636491[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_4726598689336664548) {
   out_4726598689336664548[0] = -nom_x[0] + true_x[0];
   out_4726598689336664548[1] = -nom_x[1] + true_x[1];
   out_4726598689336664548[2] = -nom_x[2] + true_x[2];
   out_4726598689336664548[3] = -nom_x[3] + true_x[3];
   out_4726598689336664548[4] = -nom_x[4] + true_x[4];
   out_4726598689336664548[5] = -nom_x[5] + true_x[5];
   out_4726598689336664548[6] = -nom_x[6] + true_x[6];
   out_4726598689336664548[7] = -nom_x[7] + true_x[7];
   out_4726598689336664548[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_8493532080001002708) {
   out_8493532080001002708[0] = 1.0;
   out_8493532080001002708[1] = 0.0;
   out_8493532080001002708[2] = 0.0;
   out_8493532080001002708[3] = 0.0;
   out_8493532080001002708[4] = 0.0;
   out_8493532080001002708[5] = 0.0;
   out_8493532080001002708[6] = 0.0;
   out_8493532080001002708[7] = 0.0;
   out_8493532080001002708[8] = 0.0;
   out_8493532080001002708[9] = 0.0;
   out_8493532080001002708[10] = 1.0;
   out_8493532080001002708[11] = 0.0;
   out_8493532080001002708[12] = 0.0;
   out_8493532080001002708[13] = 0.0;
   out_8493532080001002708[14] = 0.0;
   out_8493532080001002708[15] = 0.0;
   out_8493532080001002708[16] = 0.0;
   out_8493532080001002708[17] = 0.0;
   out_8493532080001002708[18] = 0.0;
   out_8493532080001002708[19] = 0.0;
   out_8493532080001002708[20] = 1.0;
   out_8493532080001002708[21] = 0.0;
   out_8493532080001002708[22] = 0.0;
   out_8493532080001002708[23] = 0.0;
   out_8493532080001002708[24] = 0.0;
   out_8493532080001002708[25] = 0.0;
   out_8493532080001002708[26] = 0.0;
   out_8493532080001002708[27] = 0.0;
   out_8493532080001002708[28] = 0.0;
   out_8493532080001002708[29] = 0.0;
   out_8493532080001002708[30] = 1.0;
   out_8493532080001002708[31] = 0.0;
   out_8493532080001002708[32] = 0.0;
   out_8493532080001002708[33] = 0.0;
   out_8493532080001002708[34] = 0.0;
   out_8493532080001002708[35] = 0.0;
   out_8493532080001002708[36] = 0.0;
   out_8493532080001002708[37] = 0.0;
   out_8493532080001002708[38] = 0.0;
   out_8493532080001002708[39] = 0.0;
   out_8493532080001002708[40] = 1.0;
   out_8493532080001002708[41] = 0.0;
   out_8493532080001002708[42] = 0.0;
   out_8493532080001002708[43] = 0.0;
   out_8493532080001002708[44] = 0.0;
   out_8493532080001002708[45] = 0.0;
   out_8493532080001002708[46] = 0.0;
   out_8493532080001002708[47] = 0.0;
   out_8493532080001002708[48] = 0.0;
   out_8493532080001002708[49] = 0.0;
   out_8493532080001002708[50] = 1.0;
   out_8493532080001002708[51] = 0.0;
   out_8493532080001002708[52] = 0.0;
   out_8493532080001002708[53] = 0.0;
   out_8493532080001002708[54] = 0.0;
   out_8493532080001002708[55] = 0.0;
   out_8493532080001002708[56] = 0.0;
   out_8493532080001002708[57] = 0.0;
   out_8493532080001002708[58] = 0.0;
   out_8493532080001002708[59] = 0.0;
   out_8493532080001002708[60] = 1.0;
   out_8493532080001002708[61] = 0.0;
   out_8493532080001002708[62] = 0.0;
   out_8493532080001002708[63] = 0.0;
   out_8493532080001002708[64] = 0.0;
   out_8493532080001002708[65] = 0.0;
   out_8493532080001002708[66] = 0.0;
   out_8493532080001002708[67] = 0.0;
   out_8493532080001002708[68] = 0.0;
   out_8493532080001002708[69] = 0.0;
   out_8493532080001002708[70] = 1.0;
   out_8493532080001002708[71] = 0.0;
   out_8493532080001002708[72] = 0.0;
   out_8493532080001002708[73] = 0.0;
   out_8493532080001002708[74] = 0.0;
   out_8493532080001002708[75] = 0.0;
   out_8493532080001002708[76] = 0.0;
   out_8493532080001002708[77] = 0.0;
   out_8493532080001002708[78] = 0.0;
   out_8493532080001002708[79] = 0.0;
   out_8493532080001002708[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_6631026075825776248) {
   out_6631026075825776248[0] = state[0];
   out_6631026075825776248[1] = state[1];
   out_6631026075825776248[2] = state[2];
   out_6631026075825776248[3] = state[3];
   out_6631026075825776248[4] = state[4];
   out_6631026075825776248[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_6631026075825776248[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_6631026075825776248[7] = state[7];
   out_6631026075825776248[8] = state[8];
}
void F_fun(double *state, double dt, double *out_1298071288564090354) {
   out_1298071288564090354[0] = 1;
   out_1298071288564090354[1] = 0;
   out_1298071288564090354[2] = 0;
   out_1298071288564090354[3] = 0;
   out_1298071288564090354[4] = 0;
   out_1298071288564090354[5] = 0;
   out_1298071288564090354[6] = 0;
   out_1298071288564090354[7] = 0;
   out_1298071288564090354[8] = 0;
   out_1298071288564090354[9] = 0;
   out_1298071288564090354[10] = 1;
   out_1298071288564090354[11] = 0;
   out_1298071288564090354[12] = 0;
   out_1298071288564090354[13] = 0;
   out_1298071288564090354[14] = 0;
   out_1298071288564090354[15] = 0;
   out_1298071288564090354[16] = 0;
   out_1298071288564090354[17] = 0;
   out_1298071288564090354[18] = 0;
   out_1298071288564090354[19] = 0;
   out_1298071288564090354[20] = 1;
   out_1298071288564090354[21] = 0;
   out_1298071288564090354[22] = 0;
   out_1298071288564090354[23] = 0;
   out_1298071288564090354[24] = 0;
   out_1298071288564090354[25] = 0;
   out_1298071288564090354[26] = 0;
   out_1298071288564090354[27] = 0;
   out_1298071288564090354[28] = 0;
   out_1298071288564090354[29] = 0;
   out_1298071288564090354[30] = 1;
   out_1298071288564090354[31] = 0;
   out_1298071288564090354[32] = 0;
   out_1298071288564090354[33] = 0;
   out_1298071288564090354[34] = 0;
   out_1298071288564090354[35] = 0;
   out_1298071288564090354[36] = 0;
   out_1298071288564090354[37] = 0;
   out_1298071288564090354[38] = 0;
   out_1298071288564090354[39] = 0;
   out_1298071288564090354[40] = 1;
   out_1298071288564090354[41] = 0;
   out_1298071288564090354[42] = 0;
   out_1298071288564090354[43] = 0;
   out_1298071288564090354[44] = 0;
   out_1298071288564090354[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_1298071288564090354[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_1298071288564090354[47] = -dt*stiffness_front*state[0]/state[1];
   out_1298071288564090354[48] = -dt*stiffness_front*state[0]/state[1];
   out_1298071288564090354[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_1298071288564090354[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_1298071288564090354[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_1298071288564090354[52] = dt*stiffness_front*state[0]/state[1];
   out_1298071288564090354[53] = -9.8100000000000005*dt;
   out_1298071288564090354[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_1298071288564090354[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_1298071288564090354[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_1298071288564090354[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_1298071288564090354[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_1298071288564090354[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_1298071288564090354[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_1298071288564090354[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_1298071288564090354[62] = 0;
   out_1298071288564090354[63] = 0;
   out_1298071288564090354[64] = 0;
   out_1298071288564090354[65] = 0;
   out_1298071288564090354[66] = 0;
   out_1298071288564090354[67] = 0;
   out_1298071288564090354[68] = 0;
   out_1298071288564090354[69] = 0;
   out_1298071288564090354[70] = 1;
   out_1298071288564090354[71] = 0;
   out_1298071288564090354[72] = 0;
   out_1298071288564090354[73] = 0;
   out_1298071288564090354[74] = 0;
   out_1298071288564090354[75] = 0;
   out_1298071288564090354[76] = 0;
   out_1298071288564090354[77] = 0;
   out_1298071288564090354[78] = 0;
   out_1298071288564090354[79] = 0;
   out_1298071288564090354[80] = 1;
}
void h_25(double *state, double *unused, double *out_1867846781478699106) {
   out_1867846781478699106[0] = state[6];
}
void H_25(double *state, double *unused, double *out_2140734942991484834) {
   out_2140734942991484834[0] = 0;
   out_2140734942991484834[1] = 0;
   out_2140734942991484834[2] = 0;
   out_2140734942991484834[3] = 0;
   out_2140734942991484834[4] = 0;
   out_2140734942991484834[5] = 0;
   out_2140734942991484834[6] = 1;
   out_2140734942991484834[7] = 0;
   out_2140734942991484834[8] = 0;
}
void h_24(double *state, double *unused, double *out_8564082157976091898) {
   out_8564082157976091898[0] = state[4];
   out_8564082157976091898[1] = state[5];
}
void H_24(double *state, double *unused, double *out_1412625831209187895) {
   out_1412625831209187895[0] = 0;
   out_1412625831209187895[1] = 0;
   out_1412625831209187895[2] = 0;
   out_1412625831209187895[3] = 0;
   out_1412625831209187895[4] = 1;
   out_1412625831209187895[5] = 0;
   out_1412625831209187895[6] = 0;
   out_1412625831209187895[7] = 0;
   out_1412625831209187895[8] = 0;
   out_1412625831209187895[9] = 0;
   out_1412625831209187895[10] = 0;
   out_1412625831209187895[11] = 0;
   out_1412625831209187895[12] = 0;
   out_1412625831209187895[13] = 0;
   out_1412625831209187895[14] = 1;
   out_1412625831209187895[15] = 0;
   out_1412625831209187895[16] = 0;
   out_1412625831209187895[17] = 0;
}
void h_30(double *state, double *unused, double *out_5505296309732721456) {
   out_5505296309732721456[0] = state[4];
}
void H_30(double *state, double *unused, double *out_4659067901498733461) {
   out_4659067901498733461[0] = 0;
   out_4659067901498733461[1] = 0;
   out_4659067901498733461[2] = 0;
   out_4659067901498733461[3] = 0;
   out_4659067901498733461[4] = 1;
   out_4659067901498733461[5] = 0;
   out_4659067901498733461[6] = 0;
   out_4659067901498733461[7] = 0;
   out_4659067901498733461[8] = 0;
}
void h_26(double *state, double *unused, double *out_7599580528090799597) {
   out_7599580528090799597[0] = state[7];
}
void H_26(double *state, double *unused, double *out_1600768375882571390) {
   out_1600768375882571390[0] = 0;
   out_1600768375882571390[1] = 0;
   out_1600768375882571390[2] = 0;
   out_1600768375882571390[3] = 0;
   out_1600768375882571390[4] = 0;
   out_1600768375882571390[5] = 0;
   out_1600768375882571390[6] = 0;
   out_1600768375882571390[7] = 1;
   out_1600768375882571390[8] = 0;
}
void h_27(double *state, double *unused, double *out_1168939269965633579) {
   out_1168939269965633579[0] = state[3];
}
void H_27(double *state, double *unused, double *out_2484304589698308550) {
   out_2484304589698308550[0] = 0;
   out_2484304589698308550[1] = 0;
   out_2484304589698308550[2] = 0;
   out_2484304589698308550[3] = 1;
   out_2484304589698308550[4] = 0;
   out_2484304589698308550[5] = 0;
   out_2484304589698308550[6] = 0;
   out_2484304589698308550[7] = 0;
   out_2484304589698308550[8] = 0;
}
void h_29(double *state, double *unused, double *out_7939774496315984515) {
   out_7939774496315984515[0] = state[1];
}
void H_29(double *state, double *unused, double *out_5169299245813125645) {
   out_5169299245813125645[0] = 0;
   out_5169299245813125645[1] = 1;
   out_5169299245813125645[2] = 0;
   out_5169299245813125645[3] = 0;
   out_5169299245813125645[4] = 0;
   out_5169299245813125645[5] = 0;
   out_5169299245813125645[6] = 0;
   out_5169299245813125645[7] = 0;
   out_5169299245813125645[8] = 0;
}
void h_28(double *state, double *unused, double *out_3832733997695212066) {
   out_3832733997695212066[0] = state[0];
}
void H_28(double *state, double *unused, double *out_86900228743595071) {
   out_86900228743595071[0] = 1;
   out_86900228743595071[1] = 0;
   out_86900228743595071[2] = 0;
   out_86900228743595071[3] = 0;
   out_86900228743595071[4] = 0;
   out_86900228743595071[5] = 0;
   out_86900228743595071[6] = 0;
   out_86900228743595071[7] = 0;
   out_86900228743595071[8] = 0;
}
void h_31(double *state, double *unused, double *out_4719981144997596057) {
   out_4719981144997596057[0] = state[8];
}
void H_31(double *state, double *unused, double *out_2226976478115922866) {
   out_2226976478115922866[0] = 0;
   out_2226976478115922866[1] = 0;
   out_2226976478115922866[2] = 0;
   out_2226976478115922866[3] = 0;
   out_2226976478115922866[4] = 0;
   out_2226976478115922866[5] = 0;
   out_2226976478115922866[6] = 0;
   out_2226976478115922866[7] = 0;
   out_2226976478115922866[8] = 1;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_25, H_25, NULL, in_z, in_R, in_ea, MAHA_THRESH_25);
}
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<2, 3, 0>(in_x, in_P, h_24, H_24, NULL, in_z, in_R, in_ea, MAHA_THRESH_24);
}
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_30, H_30, NULL, in_z, in_R, in_ea, MAHA_THRESH_30);
}
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_26, H_26, NULL, in_z, in_R, in_ea, MAHA_THRESH_26);
}
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_27, H_27, NULL, in_z, in_R, in_ea, MAHA_THRESH_27);
}
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_29, H_29, NULL, in_z, in_R, in_ea, MAHA_THRESH_29);
}
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_28, H_28, NULL, in_z, in_R, in_ea, MAHA_THRESH_28);
}
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_31, H_31, NULL, in_z, in_R, in_ea, MAHA_THRESH_31);
}
void car_err_fun(double *nom_x, double *delta_x, double *out_197531115231636491) {
  err_fun(nom_x, delta_x, out_197531115231636491);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_4726598689336664548) {
  inv_err_fun(nom_x, true_x, out_4726598689336664548);
}
void car_H_mod_fun(double *state, double *out_8493532080001002708) {
  H_mod_fun(state, out_8493532080001002708);
}
void car_f_fun(double *state, double dt, double *out_6631026075825776248) {
  f_fun(state,  dt, out_6631026075825776248);
}
void car_F_fun(double *state, double dt, double *out_1298071288564090354) {
  F_fun(state,  dt, out_1298071288564090354);
}
void car_h_25(double *state, double *unused, double *out_1867846781478699106) {
  h_25(state, unused, out_1867846781478699106);
}
void car_H_25(double *state, double *unused, double *out_2140734942991484834) {
  H_25(state, unused, out_2140734942991484834);
}
void car_h_24(double *state, double *unused, double *out_8564082157976091898) {
  h_24(state, unused, out_8564082157976091898);
}
void car_H_24(double *state, double *unused, double *out_1412625831209187895) {
  H_24(state, unused, out_1412625831209187895);
}
void car_h_30(double *state, double *unused, double *out_5505296309732721456) {
  h_30(state, unused, out_5505296309732721456);
}
void car_H_30(double *state, double *unused, double *out_4659067901498733461) {
  H_30(state, unused, out_4659067901498733461);
}
void car_h_26(double *state, double *unused, double *out_7599580528090799597) {
  h_26(state, unused, out_7599580528090799597);
}
void car_H_26(double *state, double *unused, double *out_1600768375882571390) {
  H_26(state, unused, out_1600768375882571390);
}
void car_h_27(double *state, double *unused, double *out_1168939269965633579) {
  h_27(state, unused, out_1168939269965633579);
}
void car_H_27(double *state, double *unused, double *out_2484304589698308550) {
  H_27(state, unused, out_2484304589698308550);
}
void car_h_29(double *state, double *unused, double *out_7939774496315984515) {
  h_29(state, unused, out_7939774496315984515);
}
void car_H_29(double *state, double *unused, double *out_5169299245813125645) {
  H_29(state, unused, out_5169299245813125645);
}
void car_h_28(double *state, double *unused, double *out_3832733997695212066) {
  h_28(state, unused, out_3832733997695212066);
}
void car_H_28(double *state, double *unused, double *out_86900228743595071) {
  H_28(state, unused, out_86900228743595071);
}
void car_h_31(double *state, double *unused, double *out_4719981144997596057) {
  h_31(state, unused, out_4719981144997596057);
}
void car_H_31(double *state, double *unused, double *out_2226976478115922866) {
  H_31(state, unused, out_2226976478115922866);
}
void car_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
void car_set_rotational_inertia(double x) {
  set_rotational_inertia(x);
}
void car_set_center_to_front(double x) {
  set_center_to_front(x);
}
void car_set_center_to_rear(double x) {
  set_center_to_rear(x);
}
void car_set_stiffness_front(double x) {
  set_stiffness_front(x);
}
void car_set_stiffness_rear(double x) {
  set_stiffness_rear(x);
}
}

const EKF car = {
  .name = "car",
  .kinds = { 25, 24, 30, 26, 27, 29, 28, 31 },
  .feature_kinds = {  },
  .f_fun = car_f_fun,
  .F_fun = car_F_fun,
  .err_fun = car_err_fun,
  .inv_err_fun = car_inv_err_fun,
  .H_mod_fun = car_H_mod_fun,
  .predict = car_predict,
  .hs = {
    { 25, car_h_25 },
    { 24, car_h_24 },
    { 30, car_h_30 },
    { 26, car_h_26 },
    { 27, car_h_27 },
    { 29, car_h_29 },
    { 28, car_h_28 },
    { 31, car_h_31 },
  },
  .Hs = {
    { 25, car_H_25 },
    { 24, car_H_24 },
    { 30, car_H_30 },
    { 26, car_H_26 },
    { 27, car_H_27 },
    { 29, car_H_29 },
    { 28, car_H_28 },
    { 31, car_H_31 },
  },
  .updates = {
    { 25, car_update_25 },
    { 24, car_update_24 },
    { 30, car_update_30 },
    { 26, car_update_26 },
    { 27, car_update_27 },
    { 29, car_update_29 },
    { 28, car_update_28 },
    { 31, car_update_31 },
  },
  .Hes = {
  },
  .sets = {
    { "rotational_inertia", car_set_rotational_inertia },
    { "center_to_front", car_set_center_to_front },
    { "center_to_rear", car_set_center_to_rear },
    { "stiffness_front", car_set_stiffness_front },
    { "stiffness_rear", car_set_stiffness_rear },
  },
  .extra_routines = {
  },
};

ekf_lib_init(car)
